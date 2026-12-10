"""Tenant-bound HealthScribe control adapter; all destinations are deployment config."""

import re
from typing import Any, Literal
from urllib.parse import unquote, urlsplit
from uuid import UUID

from botocore.exceptions import BotoCoreError, ClientError  # type: ignore[import-untyped]
from opentelemetry import trace
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

tracer = trace.get_tracer("verimed.ingestion.healthscribe")


class ScribeUnavailable(RuntimeError):
    """Categorical failure only; never include provider exception text."""


class ScribeConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    tenant_id: UUID
    account_id: str = Field(pattern=r"^[0-9]{12}$")
    region: str = Field(pattern=r"^[a-z]{2}-[a-z]+-[0-9]+$")
    bucket: str = Field(
        min_length=3, max_length=63, pattern=r"^[a-z0-9][a-z0-9.-]*[a-z0-9]$"
    )
    output_bucket: str | None = Field(
        default=None,
        min_length=3,
        max_length=63,
        pattern=r"^[a-z0-9][a-z0-9.-]*[a-z0-9]$",
    )
    data_access_role_arn: str
    key_arn: str

    @model_validator(mode="after")
    def account_scope(self) -> "ScribeConfig":
        if not re.fullmatch(
            r"arn:aws:iam::" + self.account_id + r":role/[A-Za-z0-9_+=,.@/-]+",
            self.data_access_role_arn,
        ):
            raise ValueError("INVALID_SCRIBE_ROLE_SCOPE")
        if not re.fullmatch(
            r"arn:aws:kms:"
            + self.region
            + ":"
            + self.account_id
            + r":key/[0-9a-f-]{36}",
            self.key_arn,
        ):
            raise ValueError("INVALID_SCRIBE_KEY_SCOPE")
        return self


class BoundAudio(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    tenant_id: UUID
    encounter_id: UUID
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    channels: Literal[1, 2]

    @field_validator("channels", mode="before")
    @classmethod
    def explicit_channel_count(cls, value: Any) -> Any:
        if type(value) is not int:
            raise ValueError("EXPLICIT_CHANNEL_COUNT_REQUIRED")
        return value


class JobSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    job_name: str
    state: Literal["QUEUED", "IN_PROGRESS", "COMPLETED", "FAILED"]
    reason: Literal["SCRIBE_JOB_FAILED"] | None = None
    transcript_key: str | None = None
    clinical_document_key: str | None = None


def output_key(uri: str, *, bucket: str, region: str, job_name: str) -> str:
    """Convert service output URI into an SDK key, never an arbitrary fetch URL."""
    parsed = urlsplit(uri)
    if parsed.query or parsed.fragment or parsed.username or parsed.password:
        raise ScribeUnavailable("INVALID_SCRIBE_OUTPUT_LOCATION")
    if parsed.scheme == "s3" and parsed.netloc == bucket:
        key = parsed.path.removeprefix("/")
    elif (
        parsed.scheme == "https" and parsed.netloc == "s3." + region + ".amazonaws.com"
    ):
        output_bucket, _, key = parsed.path.removeprefix("/").partition("/")
        if output_bucket != bucket:
            raise ScribeUnavailable("INVALID_SCRIBE_OUTPUT_LOCATION")
    elif (
        parsed.scheme == "https"
        and parsed.netloc == bucket + ".s3." + region + ".amazonaws.com"
    ):
        key = parsed.path.removeprefix("/")
    else:
        raise ScribeUnavailable("INVALID_SCRIBE_OUTPUT_LOCATION")
    key = unquote(key, errors="strict")
    if (
        len(key.encode()) > 1024
        or not key.startswith(job_name + "/")
        or any(part in {"", ".", ".."} for part in key.split("/"))
        or not key.endswith(".json")
    ):
        raise ScribeUnavailable("INVALID_SCRIBE_OUTPUT_LOCATION")
    return key


class HealthScribeAdapter:
    def __init__(self, client: Any, config: ScribeConfig) -> None:
        self.client = client
        self.config = config

    def identity(self, audio: BoundAudio) -> tuple[str, str]:
        if audio.tenant_id != self.config.tenant_id:
            raise ScribeUnavailable("TENANT_SCOPE_MISMATCH")
        job_name = "vm-" + audio.tenant_id.hex + "-" + audio.encounter_id.hex
        # Input objects must use conditional immutable creation in the owning IaC.
        key = f"input/{audio.tenant_id}/{audio.encounter_id}/{audio.sha256}.wav"
        return job_name, "s3://" + self.config.bucket + "/" + key

    def _snapshot(self, value: dict[str, Any], audio: BoundAudio) -> JobSnapshot:
        job_name, media = self.identity(audio)
        settings = value.get("Settings", {})
        if (
            value.get("MedicalScribeJobName") != job_name
            or value.get("Media", {}).get("MediaFileUri") != media
            or value.get("DataAccessRoleArn") != self.config.data_access_role_arn
            or bool(settings.get("ChannelIdentification")) != (audio.channels == 2)
            or bool(settings.get("ShowSpeakerLabels")) != (audio.channels == 1)
        ):
            raise ScribeUnavailable("SCRIBE_JOB_IDENTITY_MISMATCH")
        if audio.channels == 2 and sorted(
            value.get("ChannelDefinitions", []),
            key=lambda item: item.get("ChannelId", -1),
        ) != [
            {"ChannelId": 0, "ParticipantRole": "CLINICIAN"},
            {"ChannelId": 1, "ParticipantRole": "PATIENT"},
        ]:
            raise ScribeUnavailable("SCRIBE_CHANNEL_SCOPE_MISMATCH")
        state = value.get("MedicalScribeJobStatus")
        if state not in {"QUEUED", "IN_PROGRESS", "COMPLETED", "FAILED"}:
            raise ScribeUnavailable("UNKNOWN_SCRIBE_JOB_STATE")
        if state == "FAILED":
            return JobSnapshot(
                job_name=job_name, state="FAILED", reason="SCRIBE_JOB_FAILED"
            )
        if state != "COMPLETED":
            return JobSnapshot.model_validate({"job_name": job_name, "state": state})
        output = value.get("MedicalScribeOutput", {})
        if not isinstance(output, dict) or not all(
            isinstance(output.get(name), str)
            for name in ("TranscriptFileUri", "ClinicalDocumentUri")
        ):
            raise ScribeUnavailable("INCOMPLETE_SCRIBE_OUTPUT")
        return JobSnapshot(
            job_name=job_name,
            state="COMPLETED",
            transcript_key=output_key(
                output["TranscriptFileUri"],
                bucket=self.config.output_bucket or self.config.bucket,
                region=self.config.region,
                job_name=job_name,
            ),
            clinical_document_key=output_key(
                output["ClinicalDocumentUri"],
                bucket=self.config.output_bucket or self.config.bucket,
                region=self.config.region,
                job_name=job_name,
            ),
        )

    def start(self, audio: BoundAudio) -> JobSnapshot:
        job_name, uri = self.identity(audio)
        settings: dict[str, Any] = (
            {"ChannelIdentification": True, "ShowSpeakerLabels": False}
            if audio.channels == 2
            else {"ShowSpeakerLabels": True, "MaxSpeakerLabels": 2}
        )
        request: dict[str, Any] = {
            "MedicalScribeJobName": job_name,
            "Media": {"MediaFileUri": uri},
            "OutputBucketName": self.config.output_bucket or self.config.bucket,
            "DataAccessRoleArn": self.config.data_access_role_arn,
            "OutputEncryptionKMSKeyId": self.config.key_arn,
            "Settings": settings,
        }
        if audio.channels == 2:
            request["ChannelDefinitions"] = [
                {"ChannelId": 0, "ParticipantRole": "CLINICIAN"},
                {"ChannelId": 1, "ParticipantRole": "PATIENT"},
            ]
        with tracer.start_as_current_span(
            "ingestion.healthscribe.start",
            record_exception=False,
            set_status_on_exception=False,
        ):
            try:
                value = self.client.start_medical_scribe_job(**request)
                return self._snapshot(value["MedicalScribeJob"], audio)
            except ClientError as error:
                if error.response["Error"]["Code"] == "ConflictException":
                    # An uncertain earlier submission is reconciled, never duplicated.
                    return self.poll(audio)
                raise ScribeUnavailable("SCRIBE_SUBMISSION_UNAVAILABLE") from None
            except BotoCoreError:
                raise ScribeUnavailable("SCRIBE_SUBMISSION_UNAVAILABLE") from None

    def poll(self, audio: BoundAudio) -> JobSnapshot:
        job_name, _ = self.identity(audio)
        with tracer.start_as_current_span(
            "ingestion.healthscribe.status",
            record_exception=False,
            set_status_on_exception=False,
        ):
            try:
                value = self.client.get_medical_scribe_job(
                    MedicalScribeJobName=job_name
                )
                return self._snapshot(value["MedicalScribeJob"], audio)
            except (BotoCoreError, ClientError):
                raise ScribeUnavailable("SCRIBE_STATUS_UNAVAILABLE") from None
