"""Read only pinned, encrypted scribe outputs from the bound cell bucket."""

import hashlib
import json
from typing import Any, Literal

from opentelemetry import trace
from pydantic import BaseModel, ConfigDict

from .healthscribe import (
    BoundAudio,
    JobSnapshot,
    ScribeConfig,
    ScribeUnavailable,
    output_key,
)

MAX_OUTPUT_BYTES = 8 * 1024 * 1024
tracer = trace.get_tracer("verimed.ingestion.storage")


class OutputReceipt(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    key: str
    version_id: str
    sha256: str
    bytes: int


def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("DUPLICATE_SCRIBE_JSON_FIELD")
        result[key] = value
    return result


def reject_constant(value: str) -> None:
    raise ValueError("NONSTANDARD_SCRIBE_JSON_NUMBER")


def read_scribe_output(
    client: Any,
    config: ScribeConfig,
    audio: BoundAudio,
    snapshot: JobSnapshot,
    kind: Literal["transcript", "clinical"],
) -> tuple[dict[str, Any], OutputReceipt]:
    if kind not in {"transcript", "clinical"}:
        raise ScribeUnavailable("INVALID_SCRIBE_OUTPUT_KIND")
    expected_job = "vm-" + config.tenant_id.hex + "-" + audio.encounter_id.hex
    if audio.tenant_id != config.tenant_id or snapshot.job_name != expected_job:
        raise ScribeUnavailable("TENANT_JOB_SCOPE_MISMATCH")
    if snapshot.state != "COMPLETED":
        raise ScribeUnavailable("SCRIBE_OUTPUT_NOT_READY")
    key = (
        snapshot.transcript_key
        if kind == "transcript"
        else snapshot.clinical_document_key
    )
    if not key:
        raise ScribeUnavailable("SCRIBE_OUTPUT_NOT_READY")
    output_bucket = config.output_bucket or config.bucket
    output_key(
        "s3://" + output_bucket + "/" + key,
        bucket=output_bucket,
        region=config.region,
        job_name=expected_job,
    )
    with tracer.start_as_current_span(
        "ingestion.scribe.output.read",
        record_exception=False,
        set_status_on_exception=False,
    ):
        stream: Any = None
        try:
            metadata = client.head_object(
                Bucket=output_bucket, Key=key, ExpectedBucketOwner=config.account_id
            )
            length, version = metadata.get("ContentLength"), metadata.get("VersionId")
            if (
                type(length) is not int
                or not 0 < length <= MAX_OUTPUT_BYTES
                or not isinstance(version, str)
                or not version
                or version == "null"
                or metadata.get("ServerSideEncryption") != "aws:kms"
                or metadata.get("SSEKMSKeyId") != config.key_arn
            ):
                raise ScribeUnavailable("INVALID_SCRIBE_OBJECT_METADATA")
            response = client.get_object(
                Bucket=output_bucket,
                Key=key,
                VersionId=version,
                ExpectedBucketOwner=config.account_id,
            )
            stream = response.get("Body")
            if (
                stream is None
                or response.get("VersionId") != version
                or response.get("ServerSideEncryption") != "aws:kms"
                or response.get("SSEKMSKeyId") != config.key_arn
            ):
                raise ScribeUnavailable("SCRIBE_OBJECT_VERSION_MISMATCH")
            raw = stream.read(MAX_OUTPUT_BYTES + 1)
            if (
                not isinstance(raw, bytes)
                or len(raw) != length
                or len(raw) > MAX_OUTPUT_BYTES
            ):
                raise ScribeUnavailable("INVALID_SCRIBE_OBJECT_SIZE")
            content = json.loads(
                raw.decode("utf-8", errors="strict"),
                object_pairs_hook=unique_object,
                parse_constant=reject_constant,
            )
            if not isinstance(content, dict):
                raise ScribeUnavailable("INVALID_SCRIBE_OBJECT_FORMAT")
            return content, OutputReceipt(
                key=key,
                version_id=version,
                sha256=hashlib.sha256(raw).hexdigest(),
                bytes=len(raw),
            )
        except ScribeUnavailable:
            raise
        except Exception:  # noqa: BLE001 -- The private storage boundary must never echo SDK/JSON exception text.
            raise ScribeUnavailable("SCRIBE_OUTPUT_READ_UNAVAILABLE") from None
        finally:
            if stream is not None:
                try:
                    stream.close()
                except Exception:  # noqa: BLE001 -- Cleanup errors must remain categorical too.
                    raise ScribeUnavailable("SCRIBE_STREAM_CLOSE_FAILED") from None
