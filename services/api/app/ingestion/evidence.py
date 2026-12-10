"""Tenant-scoped read-only encounter evidence and bounded authenticated audio ranges."""

import re
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from .jobs import JobStore
from .normalizer import DraftEvidence, DraftSection, Turn, Word

MAX_AUDIO_RANGE = 1024 * 1024


class WorkspaceModel(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: UUID
    patient_token: str
    status: str
    started_at: datetime
    scribe_adapter: str
    note_text: str
    note_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    verification_state: Literal["NOT_AUDITED"] = "NOT_AUDITED"
    duration_ms: int
    sections: list[DraftSection]
    evidence: list[DraftEvidence]
    turns: list[Turn]
    words: list[Word]
    allergies: list[dict[str, str]]
    usage: dict[str, Any]


class EvidenceUnavailable(RuntimeError):
    pass


def read_workspace(store: JobStore, encounter_id: UUID) -> WorkspaceModel | None:
    with store.transaction() as tx:
        rows = store.execute(
            tx,
            "SELECT e.id::text,p.display_token AS patient_token,e.status,e.started_at::text,e.scribe_adapter,n.body_text AS note_text,n.sha256 AS note_sha256,n.sections,t.id::text AS transcript_id,t.metadata,a.duration_ms,r.usage FROM encounters e JOIN patients p ON p.tenant_id=e.tenant_id AND p.id=e.patient_id JOIN note_versions n ON n.tenant_id=e.tenant_id AND n.encounter_id=e.id AND n.version=1 JOIN transcripts t ON t.tenant_id=e.tenant_id AND t.encounter_id=e.id AND t.engine='healthscribe' JOIN audio_assets a ON a.tenant_id=e.tenant_id AND a.id=t.audio_asset_id JOIN ingestion_runs r ON r.tenant_id=e.tenant_id AND r.id=e.id WHERE e.id=CAST(:id AS uuid)",
            id=encounter_id,
        )
        if not rows:
            return None
        if len(rows) != 1:
            raise EvidenceUnavailable("AMBIGUOUS_ENCOUNTER_EVIDENCE")
        row = rows[0]
        turns = store.execute(
            tx,
            "SELECT id::text,turn_index,speaker_role,start_ms,end_ms,text FROM transcript_turns WHERE transcript_id=CAST(:id AS uuid) ORDER BY turn_index",
            id=row["transcript_id"],
        )
        words = store.execute(
            tx,
            "SELECT turn_id::text,word_index,text,start_ms,end_ms,confidence,alternatives FROM transcript_words WHERE transcript_id=CAST(:id AS uuid) ORDER BY word_index",
            id=row["transcript_id"],
        )
    row["started_at"] = datetime.fromisoformat(row["started_at"])
    source_ids = row["metadata"].get("source_segment_ids", [])
    if len(source_ids) != len(turns):
        raise EvidenceUnavailable("INCOMPLETE_SOURCE_ALIGNMENT")
    turn_map = {turn["id"]: source_ids[turn["turn_index"]] for turn in turns}
    clean_turns = [
        {name: turn[name] for name in ("speaker_role", "start_ms", "end_ms", "text")}
        | {"source_id": turn_map[turn["id"]]}
        for turn in turns
    ]
    clean_words = [
        {
            name: word[name]
            for name in ("text", "start_ms", "end_ms", "confidence", "alternatives")
        }
        | {"source_turn_id": turn_map.get(word["turn_id"])}
        for word in words
    ]
    return WorkspaceModel.model_validate(
        {
            name: row[name]
            for name in (
                "id",
                "patient_token",
                "status",
                "started_at",
                "scribe_adapter",
                "note_text",
                "note_sha256",
                "duration_ms",
                "usage",
            )
        }
        | {
            "sections": row["sections"]["sections"],
            "evidence": row["sections"]["evidence"],
            "turns": clean_turns,
            "words": clean_words,
            "allergies": row["metadata"].get("allergies", []),
        }
    )


def parse_range(header: str | None, total: int) -> tuple[int, int, int]:
    if total <= 0:
        raise EvidenceUnavailable("INVALID_AUDIO_LENGTH")
    if header is None:
        if total > MAX_AUDIO_RANGE:
            raise EvidenceUnavailable("AUDIO_RANGE_REQUIRED")
        return 0, total - 1, 200
    match = re.fullmatch(r"bytes=([0-9]{1,12})-([0-9]{0,12})", header)
    if match is None:
        raise EvidenceUnavailable("INVALID_AUDIO_RANGE")
    start = int(match[1])
    requested = int(match[2]) if match[2] else total - 1
    if start >= total or requested < start:
        raise EvidenceUnavailable("AUDIO_RANGE_NOT_SATISFIABLE")
    return start, min(requested, total - 1, start + MAX_AUDIO_RANGE - 1), 206


def read_audio(
    store: JobStore,
    client: Any,
    bucket: str,
    key_arn: str,
    account: str,
    encounter_id: UUID,
    range_header: str | None,
) -> tuple[bytes, int, dict[str, str]] | None:
    with store.transaction() as tx:
        rows = store.execute(
            tx,
            "SELECT s3_key,s3_version_id,sha256 FROM audio_assets WHERE encounter_id=CAST(:id AS uuid)",
            id=encounter_id,
        )
    if not rows:
        return None
    if len(rows) != 1:
        raise EvidenceUnavailable("AMBIGUOUS_AUDIO_SOURCE")
    row = rows[0]
    expected = f"input/{store.tenant_id}/{encounter_id}/{row['sha256']}.wav"
    if row["s3_key"] != expected or not row["s3_version_id"]:
        raise EvidenceUnavailable("INVALID_AUDIO_SOURCE_BINDING")
    binding = {
        "Bucket": bucket,
        "Key": expected,
        "VersionId": row["s3_version_id"],
        "ExpectedBucketOwner": account,
    }
    head = client.head_object(**binding)
    if (
        head.get("ServerSideEncryption") != "aws:kms"
        or head.get("SSEKMSKeyId") != key_arn
        or head.get("VersionId") != row["s3_version_id"]
    ):
        raise EvidenceUnavailable("INVALID_AUDIO_ENCRYPTION")
    total = head["ContentLength"]
    start, end, status = parse_range(range_header, total)
    response = client.get_object(**binding, Range=f"bytes={start}-{end}")
    stream = response["Body"]
    try:
        raw = stream.read(MAX_AUDIO_RANGE + 1)
        if (
            len(raw) != end - start + 1
            or response.get("VersionId") != row["s3_version_id"]
            or response.get("SSEKMSKeyId") != key_arn
        ):
            raise EvidenceUnavailable("INVALID_AUDIO_RANGE_RESPONSE")
    finally:
        stream.close()
    headers = {
        "Cache-Control": "private, no-store",
        "Accept-Ranges": "bytes",
        "Content-Length": str(len(raw)),
        "Vary": "Range",
        "X-Content-Type-Options": "nosniff",
    }
    if status == 206:
        headers["Content-Range"] = f"bytes {start}-{end}/{total}"
    return raw, status, headers
