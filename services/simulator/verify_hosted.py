"""Verify actual generation and encrypted immutable outputs in the tagged dev cell."""

import argparse
import base64
import hashlib
import json
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import boto3  # type: ignore[import-untyped]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--population", type=int, choices=[1, 50], default=50)
    parser.add_argument("--profile", default="default")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    session = boto3.Session(profile_name=args.profile, region_name="us-east-1")
    cf = session.client("cloudformation")

    def outputs(name: str) -> dict[str, str]:
        stack = cf.describe_stacks(StackName=name)["Stacks"][0]
        tags = {item["Key"]: item["Value"] for item in stack["Tags"]}
        if any(
            tags.get(k) != v
            for k, v in {"Project": "verimed", "Env": "dev", "Tenant": "a"}.items()
        ):
            raise ValueError("Only the authorized dev cell can be verified")
        return {item["OutputKey"]: item["OutputValue"] for item in stack["Outputs"]}

    generation, transfer = outputs("CellSynthea"), outputs("CellFhirImport")
    job = str(uuid4())
    states = session.client("stepfunctions")
    result = states.start_execution(
        stateMachineArn=generation["WorkflowArn"],
        name=job,
        input=json.dumps({"job_id": job, "population": args.population}),
    )
    report: dict[str, Any] = {
        "status": "RUNNING",
        "job_id": job,
        "population": args.population,
        "execution_arn": result["executionArn"],
        "verified_at": datetime.now(UTC).isoformat(),
    }
    path = args.output or Path(
        f"docs/synthea-security-generation-{args.population}.json"
    )
    path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(
        "Real bounded generation started; estimated AWS runtime cost under $0.05.",
        flush=True,
    )
    deadline = time.monotonic() + 2400
    while time.monotonic() < deadline:
        execution = states.describe_execution(executionArn=result["executionArn"])
        if execution["status"] != "RUNNING":
            break
        time.sleep(5)
    else:
        raise RuntimeError(
            "Generation verification timed out; inspect the recorded execution ARN"
        )
    report["execution_status"] = execution["status"]
    if execution["status"] != "SUCCEEDED":
        report["status"] = "FAIL"
        path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        raise RuntimeError("Real generation failed; execution metadata is recorded")
    s3 = session.client("s3")
    receipt = json.loads(
        s3.get_object(
            Bucket=transfer["Bucket"], Key=f"imports/{job}/metadata/ready.json"
        )["Body"].read()
    )
    if receipt["patient_count"] != args.population or receipt["status"] != "GENERATED":
        raise ValueError("Generation receipt does not match the requested population")
    version = receipt["source_version_id"]
    source = s3.get_object(
        Bucket=transfer["Bucket"],
        Key=receipt["source_key"],
        VersionId=version,
        ChecksumMode="ENABLED",
    )
    if (
        source.get("ServerSideEncryption") != "aws:kms"
        or source.get("SSEKMSKeyId") != transfer["KeyArn"]
    ):
        raise ValueError("Generation output encryption does not match this cell")
    digest = hashlib.sha256()
    size = 0
    for block in source["Body"].iter_chunks(1048576):
        digest.update(block)
        size += len(block)
    if (
        digest.hexdigest() != receipt["sha256"]
        or size != receipt["byte_count"]
        or source.get("ChecksumSHA256") != base64.b64encode(digest.digest()).decode()
    ):
        raise ValueError("Versioned source integrity verification failed")
    report.update(
        {
            "status": "PASS",
            "resources": receipt["resource_count"],
            "bytes": size,
            "source_checksum_verified": True,
            "pinned_version_verified": True,
            "kms_encryption_verified": True,
            "duration_seconds": (
                execution["stopDate"] - execution["startDate"]
            ).total_seconds(),
            "healthlake_created": False,
        }
    )
    path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {
                "status": "PASS",
                "population": args.population,
                "resources": receipt["resource_count"],
            }
        )
    )


if __name__ == "__main__":
    main()
