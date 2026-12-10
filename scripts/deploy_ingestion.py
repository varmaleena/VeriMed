"""Deploy the dev-cell ingestion runtime from existing catalog-verified resources."""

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
    parser.add_argument("--synth-only", action="store_true")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    bundle = args.bundle.resolve()
    manifest = json.loads(
        (bundle / "build-manifest.json").read_text(encoding="utf-8-sig")
    )
    if (
        manifest.get("runtime") != "python3.12"
        or manifest.get("architecture") != "arm64"
        or not manifest.get("simulator_modules")
    ):
        raise ValueError("A combined Linux ARM API/simulator bundle is required")
    for package, entries in (
        ("app", manifest["modules"]),
        ("simulator", manifest["simulator_modules"]),
    ):
        source = root / (
            "services/api/app" if package == "app" else "services/simulator/simulator"
        )
        for name, digest in entries.items():
            if Path(name).is_absolute() or ".." in Path(name).parts:
                raise ValueError("Invalid bundle manifest path")
            if (
                hashlib.sha256((source / name).read_bytes()).hexdigest() != digest
                or hashlib.sha256((bundle / package / name).read_bytes()).hexdigest()
                != digest
            ):
                raise ValueError(
                    "Runtime bundle is stale or its integrity check failed"
                )
    session = boto3.Session(profile_name="default", region_name="us-east-1")
    account = session.client("sts").get_caller_identity()["Account"]
    if account != "160885292760":
        raise ValueError("The existing authorized dev account is required")
    cf = session.client("cloudformation")

    def outputs(name: str) -> dict[str, str]:
        stack = cf.describe_stacks(StackName=name)["Stacks"][0]
        tags = {i["Key"]: i["Value"] for i in stack["Tags"]}
        if stack["StackStatus"] not in {
            "CREATE_COMPLETE",
            "UPDATE_COMPLETE",
            "UPDATE_ROLLBACK_COMPLETE",
        } or any(
            tags.get(k) != v
            for k, v in {"Project": "verimed", "Tenant": "a", "Env": "dev"}.items()
        ):
            raise ValueError("A stable tagged dev stack is required")
        return {v["OutputKey"]: v["OutputValue"] for v in stack["Outputs"]}

    assets, models, api = (
        outputs("CellIngestionAssets"),
        outputs("CellGeneratorModels"),
        outputs("CellWorklist"),
    )
    config = session.client("lambda").get_function_configuration(
        FunctionName=api["ApiFunctionName"]
    )["Environment"]["Variables"]
    if config["TENANT_ID"] != assets["TenantId"]:
        raise ValueError("The deployed tenant bindings differ")
    bedrock = session.client("bedrock")
    logging = bedrock.get_model_invocation_logging_configuration().get(
        "loggingConfig", {}
    )
    if logging.get("textDataDeliveryEnabled") or logging.get(
        "audioDataDeliveryEnabled"
    ):
        raise ValueError("Model content logging must be disabled")
    profile = bedrock.get_inference_profile(
        inferenceProfileIdentifier=models["FastModelArn"]
    )
    resources = [item["modelArn"] for item in profile["models"]]
    concurrency = session.client("lambda").get_account_settings()["AccountLimit"][
        "ConcurrentExecutions"
    ]
    request = {
        "devUnreservedConcurrency": concurrency < 103,
        "bundle": str(bundle),
        "tenantId": assets["TenantId"],
        "clusterArn": api["ClusterArn"],
        "keyArn": assets["KeyArn"],
        "inputBucket": assets["Bucket"],
        "outputBucket": assets["OutputBucket"],
        "scribeRoleArn": assets["ScribeRoleArn"],
        "modelArn": models["FastModelArn"],
        "modelResourceArns": resources,
        "guardrailArn": models["GuardrailArn"],
        "guardrailId": models["GuardrailId"],
        "guardrailVersion": models["GuardrailVersion"],
        "fhirEndpoint": config["FHIR_ENDPOINT"],
        "fhirArn": "arn:aws:healthlake:us-east-1:"
        + account
        + ":datastore/fhir/"
        + config["FHIR_ENDPOINT"].split("/datastore/")[1].split("/")[0],
        "fhirExpiresAt": config["FHIR_EXPIRES_AT"],
    }
    directory = root / ".phase2-ingestion"
    directory.mkdir(exist_ok=True)
    settings = directory / "deployment-config.json"
    settings.write_text(json.dumps(request, indent=2), encoding="utf-8")
    env = dict(
        os.environ,
        AWS_PROFILE="default",
        AWS_REGION="us-east-1",
        VERIMED_CELL_ACCOUNT=account,
        VERIMED_INGESTION_CONFIG=str(settings),
    )
    assembly = directory / "runtime-assembly"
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
    subprocess.run(
        [
            "node",
            "infra/cdk/node_modules/aws-cdk/bin/cdk",
            "synth",
            "CellIngestion",
            "--app",
            "node infra/cdk/dist/app.js",
            "-c",
            "cellIngestion=true",
            "--output",
            str(assembly),
            "--quiet",
        ],
        cwd=root,
        env=env,
        check=True,
    )
    print(
        "Added idle compute: no provisioned capacity. DynamoDB, one-minute reconciliation, workflow transitions, speech/model usage and storage are billed by usage. Admission caps: two active and twenty per day. Speech plus Polly measured component estimate: approximately USD 0.19 per 96-second encounter; model/guardrail charges are additional.",
        flush=True,
    )
    if not args.synth_only:
        subprocess.run(
            [
                "node",
                "infra/cdk/node_modules/aws-cdk/bin/cdk",
                "deploy",
                "CellIngestion",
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
        result = outputs("CellIngestion")
        (directory / "runtime-bindings.json").write_text(
            json.dumps(result, indent=2), encoding="utf-8"
        )
        print(
            json.dumps(
                {
                    "status": "DEPLOYED_NOT_YET_VERIFIED",
                    "workflow": result["WorkflowArn"],
                }
            )
        )


if __name__ == "__main__":
    main()
