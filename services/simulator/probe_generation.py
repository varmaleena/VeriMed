"""Real FHIR -> Bedrock -> Polly -> HealthScribe component verification; no fixture path."""

import argparse
import base64
import hashlib
import json
import os
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import boto3  # type: ignore[import-untyped]
from app.fhir import read_patients
from app.ingestion.healthscribe import BoundAudio, HealthScribeAdapter, ScribeConfig
from app.ingestion.normalizer import normalize_healthscribe
from app.ingestion.storage import read_scribe_output
from botocore.config import Config  # type: ignore[import-untyped]
from botocore.exceptions import ClientError  # type: ignore[import-untyped]
from simulator.audio import render_dialogue, select_voices
from simulator.context import FhirContextConfig, HealthLakeContext
from simulator.generation import plan_encounter, write_dialogue
from simulator.model_client import ModelConfig, StructuredGenerator


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    report: dict[str, Any] = {
        "status": "FAIL",
        "started_at": datetime.now(UTC).isoformat(),
        "phase2_complete": False,
    }
    stage = "preflight"
    state_file = Path(".phase2-ingestion/active-component-probe.json")
    state_file.parent.mkdir(exist_ok=True)
    try:
        session = boto3.Session(profile_name="default", region_name="us-east-1")
        config = Config(connect_timeout=4, read_timeout=30, retries={"max_attempts": 1})
        if (
            session.client("sts", config=config).get_caller_identity()["Account"]
            != "160885292760"
        ):
            raise ValueError("DEV_ACCOUNT_REQUIRED")
        cf = session.client("cloudformation", config=config)

        def stack(name: str) -> dict[str, str]:
            value = cf.describe_stacks(StackName=name)["Stacks"][0]
            tags = {tag["Key"]: tag["Value"] for tag in value["Tags"]}
            if value["StackStatus"] not in {
                "CREATE_COMPLETE",
                "UPDATE_COMPLETE",
            } or any(
                tags.get(key) != expected
                for key, expected in {
                    "Project": "verimed",
                    "Env": "dev",
                    "Tenant": "a",
                }.items()
            ):
                raise ValueError("TAGGED_DEV_STACK_REQUIRED")
            return {item["OutputKey"]: item["OutputValue"] for item in value["Outputs"]}

        assets, models, api = (
            stack("CellIngestionAssets"),
            stack("CellGeneratorModels"),
            stack("CellWorklist"),
        )
        control = session.client("bedrock", config=config)
        logging = control.get_model_invocation_logging_configuration().get(
            "loggingConfig", {}
        )
        if logging.get("textDataDeliveryEnabled") or logging.get(
            "audioDataDeliveryEnabled"
        ):
            raise ValueError("MODEL_PAYLOAD_LOGGING_MUST_BE_DISABLED")
        scribe_config = ScribeConfig(
            tenant_id=UUID(assets["TenantId"]),
            account_id="160885292760",
            region="us-east-1",
            bucket=assets["Bucket"],
            output_bucket=assets.get("OutputBucket"),
            data_access_role_arn=assets["ScribeRoleArn"],
            key_arn=assets["KeyArn"],
        )
        s3 = session.client("s3", config=config)

        def put(key: str, content: bytes, content_type: str) -> dict[str, Any]:
            response: dict[str, Any] = s3.put_object(
                Bucket=assets["Bucket"],
                Key=key,
                Body=content,
                ContentType=content_type,
                ServerSideEncryption="aws:kms",
                SSEKMSKeyId=assets["KeyArn"],
                ExpectedBucketOwner="160885292760",
                IfNoneMatch="*",
                ChecksumSHA256=base64.b64encode(
                    hashlib.sha256(content).digest()
                ).decode(),
            )
            if not response.get("VersionId"):
                raise ValueError("PINNED_SOURCE_VERSION_REQUIRED")
            return response

        if args.resume:
            state = json.loads(state_file.read_text(encoding="utf-8"))
            bound = BoundAudio.model_validate(state["audio"])
            if bound.tenant_id != scribe_config.tenant_id:
                raise ValueError("TENANT_SCOPE_MISMATCH")
        else:
            if state_file.exists():
                raise ValueError("RESUME_EXISTING_PROBE_REQUIRED")
            print(
                "Estimated bounded component probe spend: under USD 2, excluding existing idle resources. Model/guardrail cost is usage-dependent.",
                flush=True,
            )
            stage = "live_fhir_context"
            variables = session.client(
                "lambda", config=config
            ).get_function_configuration(FunctionName=api["ApiFunctionName"])[
                "Environment"
            ]["Variables"]
            for name in ("FHIR_ENDPOINT", "FHIR_EXPIRES_AT", "TENANT_ID"):
                os.environ[name] = variables[name]
            os.environ["AWS_REGION"] = "us-east-1"
            if variables["TENANT_ID"] != assets["TenantId"]:
                raise ValueError("FHIR_TENANT_SCOPE_MISMATCH")
            patients = read_patients()
            if not patients.items:
                raise ValueError("LIVE_SYNTHETIC_PATIENT_REQUIRED")
            patient = HealthLakeContext(
                session,
                FhirContextConfig(
                    endpoint=variables["FHIR_ENDPOINT"],
                    region="us-east-1",
                    expires_at=datetime.fromisoformat(variables["FHIR_EXPIRES_AT"]),
                ),
            ).read(patients.items[0].id)
            print("LIVE_FHIR_CONTEXT_READ", flush=True)
            runtime = session.client(
                "bedrock-runtime",
                config=Config(
                    connect_timeout=4, read_timeout=120, retries={"max_attempts": 0}
                ),
            )
            generator = StructuredGenerator(
                runtime,
                ModelConfig(
                    model_id=models["FastModelArn"],
                    guardrail_id=models["GuardrailId"],
                    guardrail_version=models["GuardrailVersion"],
                ),
            )
            stage = "live_encounter_plan"
            plan = plan_encounter(generator, patient)
            print("LIVE_PLAN_GENERATED", flush=True)
            stage = "live_dialogue"
            dialogue = write_dialogue(generator, patient, plan.value)
            print("LIVE_DIALOGUE_GENERATED", flush=True)
            stage = "live_polly_audio"
            polly = session.client("polly", config=config)
            rendered = render_dialogue(polly, dialogue.value, select_voices(polly))
            print("LIVE_POLLY_AUDIO_RENDERED", flush=True)
            encounter = uuid4()
            bound = BoundAudio(
                tenant_id=scribe_config.tenant_id,
                encounter_id=encounter,
                sha256=rendered.sha256,
                channels=2,
            )
            prefix = f"generation/{bound.tenant_id}/{encounter}/"
            for name, value in (
                ("context", patient),
                ("plan", plan.value),
                ("dialogue", dialogue.value),
            ):
                put(
                    prefix + name + ".json",
                    value.model_dump_json().encode(),
                    "application/json",
                )
            input_key = f"input/{bound.tenant_id}/{encounter}/{bound.sha256}.wav"
            upload = put(input_key, rendered.wav, "audio/wav")
            state = {
                "audio": bound.model_dump(mode="json"),
                "input_version_id": upload["VersionId"],
                "duration_ms": rendered.duration_ms,
                "polly_characters": rendered.billed_characters,
                "input_tokens": plan.input_tokens + dialogue.input_tokens,
                "output_tokens": plan.output_tokens + dialogue.output_tokens,
                "prompt_hashes": [plan.prompt_sha256, dialogue.prompt_sha256],
                "profile_arn": models["FastModelArn"],
            }
            state_file.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
            stage = "conditional_input_creation"
            for conditional in (True, False):
                try:
                    s3.put_object(
                        Bucket=assets["Bucket"],
                        Key=input_key,
                        Body=rendered.wav,
                        ServerSideEncryption="aws:kms",
                        SSEKMSKeyId=assets["KeyArn"],
                        **({"IfNoneMatch": "*"} if conditional else {}),
                    )
                except ClientError as error:
                    expected = (
                        {"PreconditionFailed", "412"}
                        if conditional
                        else {"AccessDenied", "403"}
                    )
                    if error.response["Error"]["Code"] not in expected:
                        raise
                else:
                    raise ValueError("INPUT_OVERWRITE_NOT_REJECTED")
            state["conditional_creation_negative_checks"] = True
            state_file.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
        if state.get("conditional_creation_negative_checks") is not True:
            raise ValueError("CONDITIONAL_UPLOAD_VERIFICATION_REQUIRED")
        adapter = HealthScribeAdapter(
            session.client("transcribe", config=config), scribe_config
        )
        stage = "healthscribe_submission"
        snapshot = adapter.start(bound)
        print("HEALTHSCRIBE_JOB_SUBMITTED_OR_RECONCILED", flush=True)
        stage = "healthscribe_completion"
        for _ in range(90):
            snapshot = adapter.poll(bound)
            if snapshot.state in {"COMPLETED", "FAILED"}:
                break
            time.sleep(10)
        if snapshot.state != "COMPLETED":
            raise ValueError("REAL_SCRIBE_JOB_NOT_COMPLETED")
        stage = "source_normalization"
        transcript, transcript_receipt = read_scribe_output(
            s3, scribe_config, bound, snapshot, "transcript"
        )
        clinical, clinical_receipt = read_scribe_output(
            s3, scribe_config, bound, snapshot, "clinical"
        )
        normalized = normalize_healthscribe(transcript, clinical)
        put(
            f"normalized/{bound.tenant_id}/{bound.encounter_id}/{normalized.note_sha256}.json",
            normalized.model_dump_json().encode(),
            "application/json",
        )
        report.update(
            status="LIVE_COMPONENT_PASS",
            actual_synthetic_fhir_context=True,
            live_model_plan_and_dialogue=True,
            real_polly_and_healthscribe=True,
            source_versions_pinned=True,
            encrypted_source_reads_verified=True,
            conditional_creation_negative_checks=state.get(
                "conditional_creation_negative_checks", False
            ),
            turns=len(normalized.turns),
            words=len(normalized.words),
            note_characters=len(normalized.note_text),
            evidence_links=len(normalized.evidence),
            unresolved_links=sum(
                not link.references_resolved for link in normalized.evidence
            ),
            source_hashes=[transcript_receipt.sha256, clinical_receipt.sha256],
            note_sha256=normalized.note_sha256,
            duration_ms=state["duration_ms"],
            model_input_tokens=state["input_tokens"],
            model_output_tokens=state["output_tokens"],
            polly_estimated_usd=state["polly_characters"] * 16 / 1_000_000,
            healthscribe_estimated_usd=max(15, state["duration_ms"] / 1000) * 0.001667,
            model_guardrail_estimate_pending=True,
            billing_measured=False,
            app_database_records_created=False,
        )
    except Exception as error:  # noqa: BLE001 -- No clinical content, signed requests or provider error text may enter reports.
        report.update(failure_stage=stage, error_type=type(error).__name__)
    Path("docs/phase2-generation-verification.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(report), flush=True)
    return 0 if report["status"] == "LIVE_COMPONENT_PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
