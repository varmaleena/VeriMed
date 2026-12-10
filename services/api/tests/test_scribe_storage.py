"""Only unit tests replace S3 transport; source content never reaches diagnostic logs."""

import hashlib
import io
from typing import Any
from uuid import UUID

import pytest
from app.ingestion.healthscribe import (
    BoundAudio,
    JobSnapshot,
    ScribeConfig,
    ScribeUnavailable,
)
from app.ingestion.storage import MAX_OUTPUT_BYTES, read_scribe_output


class Storage:
    def __init__(
        self, config: ScribeConfig, body: bytes = b'{"unit":"private-marker"}'
    ) -> None:
        self.metadata: dict[str, Any] = {
            "ContentLength": len(body),
            "VersionId": "unit-version",
            "ServerSideEncryption": "aws:kms",
            "SSEKMSKeyId": config.key_arn,
        }
        self.stream = io.BytesIO(body)
        self.response = {**self.metadata, "Body": self.stream}
        self.calls: list[dict[str, Any]] = []

    def head_object(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        return self.metadata

    def get_object(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        return self.response


def scope() -> tuple[ScribeConfig, BoundAudio, JobSnapshot]:
    config = ScribeConfig(
        tenant_id=UUID(int=1),
        account_id="123456789012",
        region="us-east-1",
        bucket="unit-evidence-bucket",
        data_access_role_arn="arn:aws:iam::123456789012:role/unit-scribe",
        key_arn="arn:aws:kms:us-east-1:123456789012:key/00000000-0000-0000-0000-000000000001",
    )
    audio = BoundAudio(
        tenant_id=config.tenant_id,
        encounter_id=UUID(int=2),
        sha256="a" * 64,
        channels=2,
    )
    name = "vm-" + config.tenant_id.hex + "-" + audio.encounter_id.hex
    return (
        config,
        audio,
        JobSnapshot(
            job_name=name,
            state="COMPLETED",
            transcript_key=name + "/transcript.json",
            clinical_document_key=name + "/clinical.json",
        ),
    )


def test_real_contract_requires_encryption_owner_and_pinned_version() -> None:
    config, audio, snapshot = scope()
    storage = Storage(config)
    content, receipt = read_scribe_output(
        storage, config, audio, snapshot, "transcript"
    )
    assert content == {"unit": "private-marker"}
    assert receipt.sha256 == hashlib.sha256(b'{"unit":"private-marker"}').hexdigest()
    assert receipt.version_id == "unit-version" and storage.stream.closed
    assert all(
        call["ExpectedBucketOwner"] == config.account_id for call in storage.calls
    )
    assert storage.calls[1]["VersionId"] == "unit-version"
    assert "private-marker" not in receipt.model_dump_json()


@pytest.mark.parametrize(
    "fault", ["other_tenant", "other_job", "other_prefix", "not_completed"]
)
def test_scope_failures_never_read_storage(fault: str) -> None:
    config, audio, snapshot = scope()
    if fault == "other_tenant":
        audio = audio.model_copy(update={"tenant_id": UUID(int=3)})
    elif fault == "other_job":
        snapshot = snapshot.model_copy(update={"job_name": "different"})
    elif fault == "other_prefix":
        snapshot = snapshot.model_copy(
            update={"transcript_key": "different/transcript.json"}
        )
    else:
        snapshot = snapshot.model_copy(update={"state": "IN_PROGRESS"})
    storage = Storage(config)
    with pytest.raises(ScribeUnavailable):
        read_scribe_output(storage, config, audio, snapshot, "transcript")
    assert not storage.calls


@pytest.mark.parametrize(
    "fault",
    ["too_large", "unversioned", "different_key", "unencrypted", "changed_version"],
)
def test_metadata_or_version_failures_are_closed(fault: str) -> None:
    config, audio, snapshot = scope()
    storage = Storage(config)
    if fault == "too_large":
        storage.metadata["ContentLength"] = MAX_OUTPUT_BYTES + 1
    elif fault == "unversioned":
        storage.metadata["VersionId"] = "null"
    elif fault == "different_key":
        storage.metadata["SSEKMSKeyId"] = "other-key"
    elif fault == "unencrypted":
        storage.metadata["ServerSideEncryption"] = "AES256"
    else:
        storage.response["VersionId"] = "changed-version"
    with pytest.raises(ScribeUnavailable):
        read_scribe_output(storage, config, audio, snapshot, "transcript")
    if fault == "changed_version":
        assert storage.stream.closed
    else:
        assert len(storage.calls) == 1


@pytest.mark.parametrize(
    "body",
    [b'{"a":1,"a":2}', b'{"a":NaN}', b'{"a":Infinity}', b"[]", b"invalid", b"\xff"],
)
def test_ambiguous_or_invalid_json_is_rejected_and_stream_closed(body: bytes) -> None:
    config, audio, snapshot = scope()
    storage = Storage(config, body)
    with pytest.raises(ScribeUnavailable):
        read_scribe_output(storage, config, audio, snapshot, "transcript")
    assert storage.stream.closed
