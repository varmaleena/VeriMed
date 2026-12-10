"""Metadata-only Step Functions tasks; generated content stays in encrypted S3/DB."""

import base64
import hashlib
import json
import os
import time
from datetime import datetime
from typing import Any
from uuid import UUID

import boto3  # type: ignore[import-untyped]
import structlog
from app.ingestion.healthscribe import BoundAudio, HealthScribeAdapter, ScribeConfig
from app.ingestion.jobs import JobStore
from app.ingestion.normalizer import normalize_healthscribe
from app.ingestion.persistence import SourceBinding, persist_scribe
from app.ingestion.storage import read_scribe_output
from app.telemetry import configure, log_trace_ids
from botocore.config import Config  # type: ignore[import-untyped]
from botocore.exceptions import ClientError  # type: ignore[import-untyped]
from opentelemetry import trace

from .audio import render_dialogue, select_voices
from .context import FhirContextConfig, HealthLakeContext
from .generation import (
    Dialogue,
    EncounterPlan,
    PatientContext,
    plan_encounter,
    write_dialogue,
)
from .model_client import ModelConfig, StructuredGenerator

provider = configure()
structlog.configure(processors=[log_trace_ids, structlog.processors.JSONRenderer()])
logger = structlog.get_logger()
tracer = trace.get_tracer("verimed.ingestion.worker")
CONFIG = Config(connect_timeout=4, read_timeout=120, retries={"max_attempts": 0})


class Runtime:
    def __init__(self) -> None:
        self.session = boto3.Session()
        self.tenant = UUID(os.environ["TENANT_ID"])
        self.account = os.environ["CELL_ACCOUNT"]
        self.bucket = os.environ["INGESTION_BUCKET"]
        self.key = os.environ["INGESTION_KEY_ARN"]
        self.s3 = self.session.client("s3", config=CONFIG)
        self.db = JobStore(
            self.session.client("rds-data", config=CONFIG),
            {
                "resourceArn": os.environ["DATABASE_CLUSTER_ARN"],
                "secretArn": os.environ["INGESTION_WORKER_SECRET_ARN"],
                "database": "verimed",
            },
            self.tenant,
            "verimed_ingestion",
        )
        self.scribe = HealthScribeAdapter(
            self.session.client("transcribe", config=CONFIG),
            ScribeConfig(
                tenant_id=self.tenant,
                account_id=self.account,
                region=os.environ["AWS_REGION"],
                bucket=self.bucket,
                output_bucket=os.environ["SCRIBE_OUTPUT_BUCKET"],
                data_access_role_arn=os.environ["SCRIBE_ROLE_ARN"],
                key_arn=self.key,
            ),
        )

    def read_json(self, key: str) -> dict[str, Any] | None:
        try:
            value = self.s3.get_object(
                Bucket=self.bucket, Key=key, ExpectedBucketOwner=self.account
            )
        except ClientError as error:
            if error.response["Error"]["Code"] in {"NoSuchKey", "404"}:
                return None
            raise
        stream = value["Body"]
        try:
            if (
                value.get("ServerSideEncryption") != "aws:kms"
                or value.get("SSEKMSKeyId") != self.key
                or not value.get("VersionId")
            ):
                raise ValueError("ENCRYPTED_CHECKPOINT_REQUIRED")
            raw = stream.read(128 * 1024 + 1)
            if len(raw) > 128 * 1024:
                raise ValueError("CHECKPOINT_SIZE_LIMIT")
            payload = json.loads(raw)
            if not isinstance(payload, dict):
                raise TypeError("CHECKPOINT_OBJECT_REQUIRED")
            return payload
        finally:
            stream.close()

    def put(self, key: str, body: bytes, content_type: str) -> str:
        digest = hashlib.sha256(body).digest()
        try:
            value = self.s3.put_object(
                Bucket=self.bucket,
                Key=key,
                Body=body,
                ContentType=content_type,
                ExpectedBucketOwner=self.account,
                ServerSideEncryption="aws:kms",
                SSEKMSKeyId=self.key,
                IfNoneMatch="*",
                ChecksumSHA256=base64.b64encode(digest).decode(),
            )
        except ClientError as error:
            if error.response["Error"]["Code"] not in {"PreconditionFailed", "412"}:
                raise
            value = self.s3.head_object(
                Bucket=self.bucket,
                Key=key,
                ExpectedBucketOwner=self.account,
                ChecksumMode="ENABLED",
            )
            if (
                value.get("ChecksumSHA256") != base64.b64encode(digest).decode()
                or value.get("SSEKMSKeyId") != self.key
            ):
                raise ValueError("IMMUTABLE_CHECKPOINT_CONFLICT") from None
        version = value.get("VersionId")
        if not isinstance(version, str) or not version or version == "null":
            raise ValueError("CHECKPOINT_VERSION_REQUIRED")
        return version

    def generate(self, run_id: UUID) -> dict[str, str]:
        run = self.db.get_private(run_id)
        if run is None or run["stage"] in {"FAILED", "READY"}:
            raise ValueError("RUN_NOT_GENERATABLE")
        prefix = f"generation/{self.tenant}/{run_id}/"
        existing = self.read_json(prefix + "binding.json")
        if existing:
            SourceBinding.model_validate(existing)
            return {"tenant_id": str(self.tenant), "run_id": str(run_id)}
        chart_data = self.read_json(prefix + "context.json")
        if chart_data is None:
            chart = HealthLakeContext(
                self.session,
                FhirContextConfig(
                    endpoint=os.environ["FHIR_ENDPOINT"],
                    region=os.environ["AWS_REGION"],
                    expires_at=datetime.fromisoformat(os.environ["FHIR_EXPIRES_AT"]),
                ),
            ).read(run["fhir_patient_id"])
            chart_data = chart.model_dump(mode="json")
            self.put(
                prefix + "context.json",
                json.dumps(chart_data).encode(),
                "application/json",
            )
        chart = PatientContext.model_validate(chart_data)
        self.db.materialize(run_id, chart.gender)
        generator = StructuredGenerator(
            self.session.client("bedrock-runtime", config=CONFIG),
            ModelConfig(
                model_id=os.environ["MODEL_FAST_ID"],
                guardrail_id=os.environ["GUARDRAIL_ID"],
                guardrail_version=os.environ["GUARDRAIL_VERSION"],
            ),
        )
        plan_data = self.read_json(prefix + "plan.json")
        if plan_data is None:
            result = plan_encounter(generator, chart)
            plan_data = {
                "value": result.value.model_dump(mode="json"),
                "input_tokens": result.input_tokens,
                "output_tokens": result.output_tokens,
                "prompt_sha256": result.prompt_sha256,
            }
            self.put(
                prefix + "plan.json", json.dumps(plan_data).encode(), "application/json"
            )
        plan = EncounterPlan.model_validate(plan_data["value"])
        self.db.update(run_id, "DIALOGUE")
        dialogue_data = self.read_json(prefix + "dialogue.json")
        if dialogue_data is None:
            dialogue_result = write_dialogue(generator, chart, plan)
            dialogue_data = {
                "value": dialogue_result.value.model_dump(mode="json"),
                "input_tokens": dialogue_result.input_tokens,
                "output_tokens": dialogue_result.output_tokens,
                "prompt_sha256": dialogue_result.prompt_sha256,
            }
            self.put(
                prefix + "dialogue.json",
                json.dumps(dialogue_data).encode(),
                "application/json",
            )
        dialogue = Dialogue.model_validate(dialogue_data["value"])
        self.db.update(run_id, "AUDIO")
        polly = self.session.client("polly", config=CONFIG)
        rendered = render_dialogue(polly, dialogue, select_voices(polly))
        audio = BoundAudio(
            tenant_id=self.tenant,
            encounter_id=run_id,
            sha256=rendered.sha256,
            channels=2,
        )
        version = self.put(
            f"input/{self.tenant}/{run_id}/{rendered.sha256}.wav",
            rendered.wav,
            "audio/wav",
        )
        binding = SourceBinding(
            audio=audio,
            input_version_id=version,
            duration_ms=rendered.duration_ms,
            sex=chart.gender,
            allergies=[
                {"code": v.code, "display": v.display, "system": v.system}
                for v in chart.allergies
            ],
        )
        self.put(
            prefix + "binding.json",
            binding.model_dump_json().encode(),
            "application/json",
        )
        usage = {
            "input_tokens": int(plan_data["input_tokens"])
            + int(dialogue_data["input_tokens"]),
            "output_tokens": int(plan_data["output_tokens"])
            + int(dialogue_data["output_tokens"]),
            "polly_characters": rendered.billed_characters,
            "duration_ms": rendered.duration_ms,
            "polly_estimated_usd": rendered.billed_characters * 16 / 1_000_000,
            "healthscribe_estimated_usd": max(15, rendered.duration_ms / 1000)
            * 0.001667,
            "model_guardrail_cost_pending": True,
            "billing_measured": False,
        }
        self.db.update(
            run_id, "SCRIBE", source=binding.model_dump(mode="json"), usage=usage
        )
        return {"tenant_id": str(self.tenant), "run_id": str(run_id)}

    def binding(self, run_id: UUID) -> SourceBinding:
        value = self.read_json(f"generation/{self.tenant}/{run_id}/binding.json")
        result = SourceBinding.model_validate(value)
        if result.audio.tenant_id != self.tenant or result.audio.encounter_id != run_id:
            raise ValueError("SOURCE_BINDING_MISMATCH")
        return result

    def submit(self, run_id: UUID, token: str) -> dict[str, str]:
        if not 1 <= len(token) <= 2048:
            raise ValueError("CALLBACK_TOKEN_REQUIRED")
        binding = self.binding(run_id)
        job, _ = self.scribe.identity(binding.audio)
        # Persist token before submission; reconciliation repairs uncertain starts.
        self.session.client("dynamodb", config=CONFIG).put_item(
            TableName=os.environ["CALLBACK_TABLE"],
            Item={
                "job": {"S": job},
                "run_id": {"S": str(run_id)},
                "token": {"S": token},
                "expires": {"N": str(int(time.time()) + 3600)},
            },
            ConditionExpression="attribute_not_exists(job) OR run_id=:run",
            ExpressionAttributeValues={":run": {"S": str(run_id)}},
        )
        self.scribe.start(binding.audio)
        return {"state": "WAITING"}

    def normalize(self, run_id: UUID) -> dict[str, str]:
        binding = self.binding(run_id)
        current = self.db.get_private(run_id)
        if current and current["stage"] == "READY":
            return {
                "tenant_id": str(self.tenant),
                "run_id": str(run_id),
                "state": "READY_FOR_AUDIT",
            }
        self.db.update(run_id, "NORMALIZING")
        snapshot = self.scribe.poll(binding.audio)
        transcript, receipt = read_scribe_output(
            self.s3, self.scribe.config, binding.audio, snapshot, "transcript"
        )
        clinical, _ = read_scribe_output(
            self.s3, self.scribe.config, binding.audio, snapshot, "clinical"
        )
        normalized = normalize_healthscribe(transcript, clinical)
        self.put(
            f"normalized/{self.tenant}/{run_id}/{normalized.note_sha256}.json",
            normalized.model_dump_json().encode(),
            "application/json",
        )
        persist_scribe(self.db, binding, normalized, receipt)
        return {
            "tenant_id": str(self.tenant),
            "run_id": str(run_id),
            "state": "READY_FOR_AUDIT",
        }

    def reconcile(self) -> dict[str, int]:
        db = self.session.client("dynamodb", config=CONFIG)
        states = self.session.client("stepfunctions", config=CONFIG)
        page = db.scan(
            TableName=os.environ["CALLBACK_TABLE"], Limit=50, ConsistentRead=True
        )
        completed = 0
        if page.get("Items"):
            self.db.expire()
        for item in page.get("Items", []):
            run_id = UUID(item["run_id"]["S"])
            binding = self.binding(run_id)
            expected, _ = self.scribe.identity(binding.audio)
            if item["job"]["S"] != expected:
                raise ValueError("CALLBACK_IDENTITY_MISMATCH")
            expired = int(item["expires"]["N"]) <= int(time.time())
            snapshot = None if expired else self.scribe.start(binding.audio)
            if (
                not expired
                and snapshot is not None
                and snapshot.state not in {"COMPLETED", "FAILED"}
            ):
                continue
            try:
                if expired or snapshot is None or snapshot.state == "FAILED":
                    states.send_task_failure(
                        taskToken=item["token"]["S"],
                        error="SCRIBE_FAILED",
                        cause="The bound speech job failed or exceeded its deadline",
                    )
                else:
                    states.send_task_success(
                        taskToken=item["token"]["S"],
                        output=json.dumps(
                            {"tenant_id": str(self.tenant), "run_id": str(run_id)}
                        ),
                    )
            except ClientError as error:
                if error.response["Error"]["Code"] not in {
                    "TaskDoesNotExist",
                    "TaskTimedOut",
                    "InvalidToken",
                }:
                    raise
            db.delete_item(
                TableName=os.environ["CALLBACK_TABLE"],
                Key={"job": {"S": expected}},
                ConditionExpression="#token=:token",
                ExpressionAttributeNames={"#token": "token"},
                ExpressionAttributeValues={":token": item["token"]},
            )
            completed += 1
        return {"reconciled": completed}


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    action = event.get("action")
    safe_action = (
        action
        if action in {"generate", "submit", "normalize", "fail", "reconcile"}
        else "invalid"
    )
    outcome = "FAILED"
    with tracer.start_as_current_span(
        "ingestion.worker.task", record_exception=False, set_status_on_exception=False
    ):
        try:
            runtime = Runtime()
            if action == "reconcile":
                result: dict[str, Any] = runtime.reconcile()
            else:
                if UUID(event["tenant_id"]) != runtime.tenant:
                    raise ValueError("TENANT_SCOPE_MISMATCH")
                run_id = UUID(event["run_id"])
                if action == "generate":
                    result = runtime.generate(run_id)
                elif action == "submit":
                    result = runtime.submit(run_id, event["task_token"])
                elif action == "normalize":
                    result = runtime.normalize(run_id)
                elif action == "fail":
                    runtime.db.update(run_id, "FAILED", failure="WORKFLOW_FAILED")
                    result = {"state": "FAILED"}
                else:
                    raise ValueError("UNSUPPORTED_INGESTION_TASK")
            outcome = "COMPLETED"
            return result
        except Exception:  # noqa: BLE001 -- never emit clinical/provider/token payloads
            raise RuntimeError("INGESTION_STAGE_FAILED") from None
        finally:
            logger.info(
                "ingestion_task",
                action=safe_action,
                outcome=outcome,
                IngestionTasks=1,
                _aws={
                    "Timestamp": int(time.time() * 1000),
                    "CloudWatchMetrics": [
                        {
                            "Namespace": "VeriMed/Ingestion",
                            "Dimensions": [["action", "outcome"]],
                            "Metrics": [{"Name": "IngestionTasks", "Unit": "Count"}],
                        }
                    ],
                },
            )
            provider.force_flush(timeout_millis=1500)
