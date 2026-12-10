"""Atomic immutable persistence of real normalized source evidence, not generated fixtures."""

import json
from uuid import uuid5

from opentelemetry import trace
from pydantic import BaseModel, ConfigDict, Field

from .healthscribe import BoundAudio
from .jobs import JobStore, patient_token
from .normalizer import NormalizedScribe
from .storage import OutputReceipt

tracer = trace.get_tracer("verimed.ingestion.persistence")


class SourceBinding(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    audio: BoundAudio
    input_version_id: str = Field(min_length=1, max_length=1024)
    duration_ms: int = Field(gt=0, le=600_000)
    birth_year: int | None = Field(default=None, ge=1850, le=2100)
    sex: str | None = None
    allergies: list[dict[str, str]] = Field(default_factory=list, max_length=20)


def persist_scribe(
    store: JobStore,
    source: SourceBinding,
    normalized: NormalizedScribe,
    receipt: OutputReceipt,
) -> None:
    if source.audio.tenant_id != store.tenant_id:
        raise ValueError("TENANT_SCOPE_MISMATCH")
    # Re-validate even if caller bypassed Pydantic with model_copy/model_construct.
    normalized = NormalizedScribe.model_validate_json(normalized.model_dump_json())
    run_id = source.audio.encounter_id
    with (
        tracer.start_as_current_span(
            "ingestion.evidence.persist",
            record_exception=False,
            set_status_on_exception=False,
        ),
        store.transaction() as tx,
    ):
        runs = store.execute(
            tx,
            "SELECT fhir_patient_id,stage,usage FROM ingestion_runs WHERE id=CAST(:run AS uuid) FOR UPDATE",
            run=run_id,
        )
        if len(runs) != 1 or runs[0]["stage"] == "FAILED":
            raise ValueError("INGESTION_RUN_REQUIRED")
        if runs[0]["stage"] == "READY":
            notes = store.execute(
                tx,
                "SELECT sha256 FROM note_versions WHERE encounter_id=CAST(:run AS uuid) AND version=1",
                run=run_id,
            )
            if len(notes) != 1 or notes[0]["sha256"] != normalized.note_sha256:
                raise ValueError("EXISTING_NOTE_INTEGRITY_MISMATCH")
            return
        patient_id = uuid5(store.tenant_id, "patient:" + runs[0]["fhir_patient_id"])
        audio_id, transcript_id, note_id = (
            uuid5(run_id, name) for name in ("audio", "healthscribe", "note:1")
        )
        store.execute(
            tx,
            "INSERT INTO patients(tenant_id,id,fhir_patient_id,display_token,birth_year,sex,source) VALUES(CAST(:tenant AS uuid),CAST(:id AS uuid),:fhir,:token,:birth,:sex,'Synthea') ON CONFLICT(tenant_id,fhir_patient_id) DO NOTHING",
            tenant=store.tenant_id,
            id=patient_id,
            fhir=runs[0]["fhir_patient_id"],
            token=patient_token(store.tenant_id, runs[0]["fhir_patient_id"]),
            birth=source.birth_year,
            sex=source.sex,
        )
        patient = store.execute(
            tx,
            "SELECT id::text FROM patients WHERE fhir_patient_id=:fhir",
            fhir=runs[0]["fhir_patient_id"],
        )[0]["id"]
        store.execute(
            tx,
            "INSERT INTO encounters(tenant_id,id,patient_id,scribe_adapter,status,started_at,source) SELECT tenant_id,id,CAST(:patient AS uuid),'healthscribe','INGESTING',created_at,'simulator' FROM ingestion_runs WHERE id=CAST(:run AS uuid) ON CONFLICT(tenant_id,id) DO NOTHING",
            patient=patient,
            run=run_id,
        )
        input_key = f"input/{store.tenant_id}/{run_id}/{source.audio.sha256}.wav"
        store.execute(
            tx,
            "INSERT INTO audio_assets(tenant_id,id,encounter_id,s3_key,s3_version_id,duration_ms,sha256,sample_rate) VALUES(CAST(:tenant AS uuid),CAST(:id AS uuid),CAST(:run AS uuid),:key,:version,:duration,:sha,16000)",
            tenant=store.tenant_id,
            id=audio_id,
            run=run_id,
            key=input_key,
            version=source.input_version_id,
            duration=source.duration_ms,
            sha=source.audio.sha256,
        )
        metadata = {
            "offset_unit": normalized.offset_unit,
            "evidence": [v.model_dump() for v in normalized.evidence],
            "source_segment_ids": [v.source_id for v in normalized.turns],
            "allergies": source.allergies,
        }
        store.execute(
            tx,
            "INSERT INTO transcripts(tenant_id,id,encounter_id,audio_asset_id,engine,provider_job_id,raw_s3_key,raw_s3_version_id,sha256,metadata) VALUES(CAST(:tenant AS uuid),CAST(:id AS uuid),CAST(:run AS uuid),CAST(:audio AS uuid),'healthscribe',:job,:key,:version,:sha,CAST(:metadata AS jsonb))",
            tenant=store.tenant_id,
            id=transcript_id,
            run=run_id,
            audio=audio_id,
            job="vm-" + store.tenant_id.hex + "-" + run_id.hex,
            key=receipt.key,
            version=receipt.version_id,
            sha=receipt.sha256,
            metadata=json.dumps(metadata),
        )
        turn_ids = {
            turn.source_id: uuid5(transcript_id, str(index))
            for index, turn in enumerate(normalized.turns)
        }
        turns = [
            {
                "id": str(turn_ids[v.source_id]),
                "turn_index": i,
                "speaker_role": v.speaker_role,
                "start_ms": v.start_ms,
                "end_ms": v.end_ms,
                "text": v.text,
            }
            for i, v in enumerate(normalized.turns)
        ]
        store.execute(
            tx,
            "INSERT INTO transcript_turns(tenant_id,id,transcript_id,turn_index,speaker_role,start_ms,end_ms,text) SELECT CAST(:tenant AS uuid),x.id,CAST(:transcript AS uuid),x.turn_index,x.speaker_role,x.start_ms,x.end_ms,x.text FROM jsonb_to_recordset(CAST(:rows AS jsonb)) AS x(id uuid,turn_index integer,speaker_role text,start_ms bigint,end_ms bigint,text text)",
            tenant=store.tenant_id,
            transcript=transcript_id,
            rows=json.dumps(turns),
        )
        words = [
            {
                "id": str(uuid5(transcript_id, "word:" + str(i))),
                "turn_id": str(turn_ids[v.source_turn_id])
                if v.source_turn_id
                else None,
                "word_index": i,
                "text": v.text,
                "start_ms": v.start_ms,
                "end_ms": v.end_ms,
                "confidence": v.confidence,
                "alternatives": [a.model_dump() for a in v.alternatives],
            }
            for i, v in enumerate(normalized.words)
        ]
        store.execute(
            tx,
            "INSERT INTO transcript_words(tenant_id,id,transcript_id,turn_id,word_index,text,start_ms,end_ms,confidence,alternatives) SELECT CAST(:tenant AS uuid),x.id,CAST(:transcript AS uuid),x.turn_id,x.word_index,x.text,x.start_ms,x.end_ms,x.confidence,x.alternatives FROM jsonb_to_recordset(CAST(:rows AS jsonb)) AS x(id uuid,turn_id uuid,word_index integer,text text,start_ms bigint,end_ms bigint,confidence double precision,alternatives jsonb)",
            tenant=store.tenant_id,
            transcript=transcript_id,
            rows=json.dumps(words),
        )
        sections = {
            "offset_unit": normalized.offset_unit,
            "sections": [v.model_dump() for v in normalized.sections],
            "evidence": [v.model_dump() for v in normalized.evidence],
        }
        store.execute(
            tx,
            "INSERT INTO note_versions(tenant_id,id,encounter_id,version,kind,body_text,sections,sha256) VALUES(CAST(:tenant AS uuid),CAST(:id AS uuid),CAST(:run AS uuid),1,'ai_draft',:body,CAST(:sections AS jsonb),:sha)",
            tenant=store.tenant_id,
            id=note_id,
            run=run_id,
            body=normalized.note_text,
            sections=json.dumps(sections),
            sha=normalized.note_sha256,
        )
        store.execute(
            tx,
            "UPDATE encounters SET status='READY_FOR_AUDIT' WHERE id=CAST(:run AS uuid)",
            run=run_id,
        )
        store.execute(
            tx,
            "UPDATE ingestion_runs SET stage='READY',updated_at=clock_timestamp() WHERE id=CAST(:run AS uuid)",
            run=run_id,
        )
