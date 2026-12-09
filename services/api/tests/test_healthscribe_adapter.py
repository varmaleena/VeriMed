"""Only these unit tests substitute AWS; live acceptance is separately required."""

import copy
from typing import Any
from uuid import UUID

import pytest
from app.ingestion.healthscribe import (
    BoundAudio,
    HealthScribeAdapter,
    ScribeConfig,
    ScribeUnavailable,
    output_key,
)
from botocore.exceptions import ClientError  # type: ignore[import-untyped]
from pydantic import ValidationError


def config() -> ScribeConfig:
    return ScribeConfig(
        tenant_id=UUID(int=1),
        account_id="123456789012",
        region="us-east-1",
        bucket="unit-scribe-bucket",
        data_access_role_arn="arn:aws:iam::123456789012:role/unit-scribe",
        key_arn="arn:aws:kms:us-east-1:123456789012:key/00000000-0000-0000-0000-000000000001",
    )


def audio(channels: int = 2) -> BoundAudio:
    return BoundAudio.model_validate(
        {
            "tenant_id": UUID(int=1),
            "encounter_id": UUID(int=2),
            "sha256": "a" * 64,
            "channels": channels,
        }
    )


class Service:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.snapshot: dict[str, Any] = {}
        self.conflict = False

    def start_medical_scribe_job(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        if self.conflict:
            raise ClientError(
                {
                    "Error": {
                        "Code": "ConflictException",
                        "Message": "unit-private-provider-message",
                    }
                },
                "StartMedicalScribeJob",
            )
        self.snapshot = {**kwargs, "MedicalScribeJobStatus": "IN_PROGRESS"}
        return {"MedicalScribeJob": self.snapshot}

    def get_medical_scribe_job(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        return {"MedicalScribeJob": self.snapshot}


@pytest.mark.parametrize("channels", [1, 2])
def test_submission_is_tenant_bound_encrypted_and_channel_aware(channels: int) -> None:
    service = Service()
    adapter = HealthScribeAdapter(service, config())
    state = adapter.start(audio(channels))
    assert state.state == "IN_PROGRESS"
    request = service.calls[0]
    assert request["OutputEncryptionKMSKeyId"] == config().key_arn
    assert request["DataAccessRoleArn"] == config().data_access_role_arn
    assert request["OutputBucketName"] == config().bucket
    assert request["Media"]["MediaFileUri"].endswith("/" + "a" * 64 + ".wav")
    assert ("ChannelDefinitions" in request) == (channels == 2)
    assert bool(request["Settings"].get("ChannelIdentification")) == (channels == 2)


def test_other_tenant_never_calls_aws() -> None:
    service = Service()
    foreign = audio().model_copy(update={"tenant_id": UUID(int=3)})
    with pytest.raises(ScribeUnavailable, match="TENANT_SCOPE_MISMATCH"):
        HealthScribeAdapter(service, config()).start(foreign)
    assert not service.calls


@pytest.mark.parametrize("channels", [True, False, "2", 2.0, 0, 3])
def test_channel_metadata_cannot_be_coerced(channels: Any) -> None:
    values = audio().model_dump()
    values["channels"] = channels
    with pytest.raises(ValidationError):
        BoundAudio.model_validate(values)


def test_uncertain_submission_reconciles_without_duplicating_a_job() -> None:
    service = Service()
    adapter = HealthScribeAdapter(service, config())
    first = adapter.start(audio())
    service.conflict = True
    assert adapter.start(audio()) == first
    assert len(service.calls) == 3
    changed = audio().model_copy(update={"sha256": "b" * 64})
    with pytest.raises(ScribeUnavailable, match="SCRIBE_JOB_IDENTITY_MISMATCH"):
        adapter.start(changed)


def test_failure_reason_cannot_echo_provider_content() -> None:
    service = Service()
    adapter = HealthScribeAdapter(service, config())
    adapter.start(audio())
    service.snapshot.update(
        MedicalScribeJobStatus="FAILED", FailureReason="unit-private-provider-message"
    )
    result = adapter.poll(audio())
    assert result.reason == "SCRIBE_JOB_FAILED"
    assert "unit-private" not in result.model_dump_json()


def test_completed_outputs_stay_in_the_bound_bucket_and_job() -> None:
    service = Service()
    adapter = HealthScribeAdapter(service, config())
    initial = adapter.start(audio())
    service.snapshot.update(
        MedicalScribeJobStatus="COMPLETED",
        MedicalScribeOutput={
            "TranscriptFileUri": f"s3://unit-scribe-bucket/{initial.job_name}/transcript.json",
            "ClinicalDocumentUri": f"https://s3.us-east-1.amazonaws.com/unit-scribe-bucket/{initial.job_name}/clinical.json",
        },
    )
    result = adapter.poll(audio())
    assert result.transcript_key == initial.job_name + "/transcript.json"
    assert result.clinical_document_key == initial.job_name + "/clinical.json"
    service.snapshot["MedicalScribeOutput"]["TranscriptFileUri"] = (
        "https://external.example.invalid/secret.json"
    )
    with pytest.raises(ScribeUnavailable, match="INVALID_SCRIBE_OUTPUT_LOCATION"):
        adapter.poll(audio())


@pytest.mark.parametrize(
    "uri",
    [
        "s3://other-bucket/unit-job/transcript.json",
        "s3://unit-scribe-bucket/other-job/transcript.json",
        "https://s3.us-east-1.amazonaws.com.evil.invalid/unit-scribe-bucket/unit-job/transcript.json",
        "https://s3.us-east-1.amazonaws.com/unit-scribe-bucket/unit-job/transcript.json?secret=x",
        "s3://unit-scribe-bucket/unit-job/%2e%2e/transcript.json",
        "s3://unit-scribe-bucket/unit-job//transcript.json",
        "s3://unit-scribe-bucket/unit-job/raw.txt",
    ],
)
def test_output_locations_cannot_escape_scope(uri: str) -> None:
    with pytest.raises(ScribeUnavailable):
        output_key(
            uri, bucket="unit-scribe-bucket", region="us-east-1", job_name="unit-job"
        )


@pytest.mark.parametrize("fault", ["role", "key", "channel", "state"])
def test_configuration_and_returned_job_scope_are_not_trusted(fault: str) -> None:
    values = copy.deepcopy(config().model_dump())
    if fault == "role":
        values["data_access_role_arn"] = "arn:aws:iam::999999999999:role/unit-scribe"
    elif fault == "key":
        values["key_arn"] = values["key_arn"].replace("us-east-1", "us-west-2")
    if fault in {"role", "key"}:
        with pytest.raises(ValidationError):
            ScribeConfig.model_validate(values)
        return
    service = Service()
    adapter = HealthScribeAdapter(service, config())
    adapter.start(audio())
    if fault == "channel":
        service.snapshot["ChannelDefinitions"][0]["ParticipantRole"] = "PATIENT"
    else:
        service.snapshot["MedicalScribeJobStatus"] = "UNRECOGNIZED"
    with pytest.raises(ScribeUnavailable):
        adapter.poll(audio())
