"""Bind existing dev API to ingestion without removing FHIR, tracing or Sentry settings."""

import argparse
import hashlib
import json
import os
import subprocess
from pathlib import Path

import boto3  # type: ignore[import-untyped]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    bundle = args.bundle.resolve()
    manifest = json.loads(
        (bundle / "build-manifest.json").read_text(encoding="utf-8-sig")
    )
    if (
        manifest.get("architecture") != "arm64"
        or manifest.get("runtime") != "python3.12"
    ):
        raise ValueError("Linux ARM bundle required")
    for name, digest in manifest["modules"].items():
        if Path(name).is_absolute() or ".." in Path(name).parts:
            raise ValueError("Invalid module path")
        if (
            hashlib.sha256((root / "services/api/app" / name).read_bytes()).hexdigest()
            != digest
            or hashlib.sha256((bundle / "app" / name).read_bytes()).hexdigest()
            != digest
        ):
            raise ValueError("API bundle is stale")
    session = boto3.Session(profile_name="default", region_name="us-east-1")
    account = session.client("sts").get_caller_identity()["Account"]
    if account != "160885292760":
        raise ValueError("The existing authorized dev account is required")
    cf = session.client("cloudformation")

    def outputs(name: str) -> dict[str, str]:
        stack = cf.describe_stacks(StackName=name)["Stacks"][0]
        tags = {v["Key"]: v["Value"] for v in stack["Tags"]}
        if stack["StackStatus"] not in {
            "CREATE_COMPLETE",
            "UPDATE_COMPLETE",
            "UPDATE_ROLLBACK_COMPLETE",
        } or any(
            tags.get(k) != v
            for k, v in {"Project": "verimed", "Env": "dev", "Tenant": "a"}.items()
        ):
            raise ValueError("Stable tagged dev stack required")
        return {v["OutputKey"]: v["OutputValue"] for v in stack["Outputs"]}

    api, identity, ingestion, assets = (
        outputs("CellWorklist"),
        outputs("CellIdentity"),
        outputs("CellIngestion"),
        outputs("CellIngestionAssets"),
    )
    variables = session.client("lambda").get_function_configuration(
        FunctionName=api["ApiFunctionName"]
    )["Environment"]["Variables"]
    if (
        variables["COGNITO_CLIENT_ID"] != identity["ClientId"]
        or variables["TENANT_ID"] != assets["TenantId"]
    ):
        raise ValueError("Tenant/identity binding mismatch")
    datastore = variables["FHIR_ENDPOINT"].split("/datastore/")[1].split("/")[0]
    described = session.client("healthlake").describe_fhir_datastore(
        DatastoreId=datastore
    )["DatastoreProperties"]
    key = described["SseConfiguration"]["KmsEncryptionConfig"]["KmsKeyId"]
    key_arn = session.client("kms").describe_key(KeyId=key)["KeyMetadata"]["Arn"]
    revision = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=root, text=True
    ).strip()
    env = dict(
        os.environ,
        AWS_PROFILE="default",
        AWS_REGION="us-east-1",
        VERIMED_CELL_ACCOUNT=account,
        VERIMED_API_BUNDLE=str(bundle),
        VERIMED_TENANT_ID=variables["TENANT_ID"],
        AUTH_COGNITO_ID=identity["ClientId"],
        AUTH_COGNITO_ISSUER=identity["Issuer"],
        FHIR_ENDPOINT=variables["FHIR_ENDPOINT"],
        FHIR_DATASTORE_ARN=described["DatastoreArn"],
        FHIR_KMS_KEY_ARN=key_arn,
        VERIMED_FHIR_EXPIRES_AT=variables["FHIR_EXPIRES_AT"],
        SENTRY_RELEASE=revision,
        VERIMED_INGESTION_WORKFLOW_ARN=ingestion["WorkflowArn"],
        SIMULATOR_DATABASE_SECRET_ARN=ingestion["AdmissionSecretArn"],
        VERIMED_INGESTION_BUCKET=assets["Bucket"],
        VERIMED_INGESTION_KEY_ARN=assets["KeyArn"],
    )
    assembly = root / ".phase2-ingestion/api-assembly"
    subprocess.run(
        [
            "node",
            "infra/cdk/node_modules/typescript/bin/tsc",
            "-p",
            "infra/cdk/tsconfig.json",
        ],
        cwd=root,
        check=True,
    )
    command = ["node", "infra/cdk/node_modules/aws-cdk/bin/cdk"]
    subprocess.run(
        command
        + [
            "synth",
            "CellWorklist",
            "--app",
            "node infra/cdk/dist/app.js",
            "-c",
            "cellWorklist=true",
            "-c",
            "cellObservability=true",
            "-c",
            "cellTracing=true",
            "-c",
            "cellErrorReporting="
            + ("true" if variables.get("SENTRY_DSN_SECRET_ARN") else "false"),
            "--output",
            str(assembly),
            "--quiet",
        ],
        cwd=root,
        env=env,
        check=True,
    )
    subprocess.run(
        command
        + [
            "deploy",
            "CellWorklist",
            "--app",
            str(assembly),
            "--profile",
            "default",
            "--require-approval",
            "never",
        ],
        cwd=root,
        env=env,
        check=True,
    )
    print(
        json.dumps(
            {
                "status": "BOUND_NOT_YET_VERIFIED",
                "source_revision": revision,
                "fhir_expiry_preserved": True,
                "read_only_secret_preserved": True,
            }
        )
    )


if __name__ == "__main__":
    main()
