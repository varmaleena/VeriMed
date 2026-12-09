"""Verify deployed ingestion configuration; does not claim a completed ingestion job."""

import json
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import boto3  # type: ignore[import-untyped]
from botocore.config import Config  # type: ignore[import-untyped]


def main() -> int:
    report: dict[str, object] = {
        "status": "FAIL",
        "verified_at": datetime.now(UTC).isoformat(),
    }
    try:
        session = boto3.Session(profile_name="default", region_name="us-east-1")
        settings = Config(
            connect_timeout=4, read_timeout=15, retries={"max_attempts": 1}
        )
        account = session.client("sts", config=settings).get_caller_identity()[
            "Account"
        ]
        if account != "160885292760":
            raise ValueError("UNEXPECTED_ACCOUNT")
        stack = session.client("cloudformation", config=settings).describe_stacks(
            StackName="CellIngestionAssets"
        )["Stacks"][0]
        tags = {tag["Key"]: tag["Value"] for tag in stack["Tags"]}
        if stack["StackStatus"] not in {"CREATE_COMPLETE", "UPDATE_COMPLETE"} or any(
            tags.get(k) != v
            for k, v in {"Project": "verimed", "Env": "dev", "Tenant": "a"}.items()
        ):
            raise ValueError("UNEXPECTED_STACK_SCOPE")
        outputs = {
            value["OutputKey"]: value["OutputValue"] for value in stack["Outputs"]
        }
        tenant = UUID(outputs["TenantId"])
        s3 = session.client("s3", config=settings)
        scope = {"Bucket": outputs["Bucket"], "ExpectedBucketOwner": account}
        encryption = s3.get_bucket_encryption(**scope)[
            "ServerSideEncryptionConfiguration"
        ]["Rules"]
        if len(encryption) != 1 or encryption[0][
            "ApplyServerSideEncryptionByDefault"
        ] != {"SSEAlgorithm": "aws:kms", "KMSMasterKeyID": outputs["KeyArn"]}:
            raise ValueError("ENCRYPTION_SCOPE_MISMATCH")
        if s3.get_bucket_versioning(**scope).get("Status") != "Enabled":
            raise ValueError("VERSIONING_REQUIRED")
        public = s3.get_public_access_block(**scope)["PublicAccessBlockConfiguration"]
        if not all(
            public.get(key) is True
            for key in (
                "BlockPublicAcls",
                "IgnorePublicAcls",
                "BlockPublicPolicy",
                "RestrictPublicBuckets",
            )
        ):
            raise ValueError("PUBLIC_ACCESS_NOT_BLOCKED")
        if not s3.get_bucket_logging(**scope).get("LoggingEnabled"):
            raise ValueError("ACCESS_LOGGING_REQUIRED")
        policy = json.loads(s3.get_bucket_policy(**scope)["Policy"])
        input_resource = (
            "arn:aws:s3:::" + outputs["Bucket"] + "/input/" + str(tenant) + "/*"
        )
        if not any(
            statement.get("Effect") == "Deny"
            and statement.get("Action") == "s3:PutObject"
            and statement.get("Resource") == input_resource
            and statement.get("Condition", {}).get("Null", {}).get("s3:if-none-match")
            == "true"
            and str(
                statement.get("Condition", {})
                .get("Bool", {})
                .get("s3:ObjectCreationOperation")
            ).lower()
            == "true"
            for statement in policy["Statement"]
        ):
            raise ValueError("IMMUTABLE_CREATION_POLICY_REQUIRED")
        role = session.client("iam", config=settings).get_role(
            RoleName=outputs["ScribeRoleArn"].rsplit("/", 1)[1]
        )["Role"]
        expected_arn = (
            "arn:aws:transcribe:us-east-1:"
            + account
            + ":medical-scribe-job/vm-"
            + tenant.hex
            + "-*"
        )
        trust = role["AssumeRolePolicyDocument"]["Statement"]
        if (
            len(trust) != 1
            or trust[0].get("Principal") != {"Service": "transcribe.amazonaws.com"}
            or trust[0].get("Condition")
            != {
                "StringEquals": {"aws:SourceAccount": account},
                "ArnLike": {"aws:SourceArn": expected_arn},
            }
        ):
            raise ValueError("SERVICE_TRUST_SCOPE_MISMATCH")
        report.update(
            status="CONFIGURATION_PASS_LIVE_JOB_PENDING",
            encrypted_versioned_private_evidence=True,
            conditional_input_creation_enforced=True,
            account_region_tenant_job_trust=True,
            added_compute_resources=0,
            live_scribe_job_verified=False,
            clinical_records_created=False,
        )
    except Exception:  # noqa: BLE001 -- Never echo cloud payloads or identifiers from unexpected errors.
        report["reason"] = "INGESTION_ASSET_CONFIGURATION_CHECK_FAILED"
    Path("docs/ingestion-assets-verification.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(report))
    return 0 if report["status"] != "FAIL" else 1


if __name__ == "__main__":
    raise SystemExit(main())
