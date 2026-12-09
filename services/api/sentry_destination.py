"""Populate an IaC-owned dev destination from the authenticated Sentry CLI; never log DSNs."""

import argparse
import hashlib
import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import boto3  # type: ignore[import-untyped]
from app.error_reporting import valid_dsn
from botocore.exceptions import ClientError  # type: ignore[import-untyped]


def cli_json(arguments: list[str]) -> Any:
    executable = shutil.which("sentry") or str(Path.home() / ".local/bin/sentry.exe")
    result = subprocess.run(
        [executable, *arguments],
        capture_output=True,
        text=True,
        timeout=45,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError("SENTRY_COMMAND_FAILED")
    return json.loads(result.stdout)


def items(result: Any) -> list[dict[str, Any]]:
    values = result.get("data") if isinstance(result, dict) else result
    if not isinstance(values, list) or not all(
        isinstance(item, dict) for item in values
    ):
        raise ValueError("INVALID_SENTRY_RESPONSE")
    return values


def dev_stack(session: Any) -> tuple[dict[str, Any], dict[str, str]]:
    account = session.client("sts").get_caller_identity()["Account"]
    if account != "160885292760":
        raise ValueError("ONLY_AUTHORIZED_DEV_ACCOUNT")
    stack = session.client("cloudformation").describe_stacks(StackName="CellWorklist")[
        "Stacks"
    ][0]
    tags = {tag["Key"]: tag["Value"] for tag in stack["Tags"]}
    if stack["StackStatus"] not in {"CREATE_COMPLETE", "UPDATE_COMPLETE"} or any(
        tags.get(k) != v
        for k, v in {"Project": "verimed", "Env": "dev", "Tenant": "a"}.items()
    ):
        raise ValueError("ONLY_TAGGED_DEV_CELL")
    return stack, {item["OutputKey"]: item["OutputValue"] for item in stack["Outputs"]}


def target(value: str) -> str:
    if not re.fullmatch(r"[a-z0-9-]+/[a-z0-9-]+", value):
        raise argparse.ArgumentTypeError("Use an explicit organization/project target")
    return value


def configure_project_privacy(destination: str) -> None:
    current = cli_json(["api", f"projects/{destination}/"])
    policy = (
        json.loads(current["relayPiiConfig"])
        if current.get("relayPiiConfig")
        else {"rules": {}, "applications": {}}
    )
    rule = {"type": "anything", "redaction": {"method": "remove"}}
    existing = policy.setdefault("rules", {}).get("verimed_geo")
    if existing is not None and existing != rule:
        raise ValueError("MANAGED_PRIVACY_RULE_CONFLICT")
    policy["rules"]["verimed_geo"] = rule
    applied = policy.setdefault("applications", {}).setdefault("$user.geo.**", [])
    if "verimed_geo" not in applied:
        applied.append("verimed_geo")
    settings = cli_json(
        [
            "api",
            f"projects/{destination}/",
            "-X",
            "PUT",
            "--data",
            json.dumps(
                {
                    "dataScrubber": True,
                    "dataScrubberDefaults": True,
                    "scrubIPAddresses": True,
                    "scrapeJavaScript": False,
                    "relayPiiConfig": json.dumps(policy),
                }
            ),
        ]
    )
    if not isinstance(settings, dict) or any(
        settings.get(name) is not expected
        for name, expected in {
            "dataScrubber": True,
            "dataScrubberDefaults": True,
            "scrubIPAddresses": True,
            "scrapeJavaScript": False,
        }.items()
    ):
        raise ValueError("PROJECT_PRIVACY_UNCONFIRMED")
    if json.loads(settings.get("relayPiiConfig") or "{}") != policy:
        raise ValueError("PROJECT_PRIVACY_UNCONFIRMED")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", type=target)
    parser.add_argument("--profile", default="default")
    args = parser.parse_args()
    try:
        session = boto3.Session(profile_name=args.profile, region_name="us-east-1")
        _, outputs = dev_stack(session)
        arn = outputs["ErrorReportingSecretArn"]
        configure_project_privacy(args.target)
        active = [
            item
            for item in items(cli_json(["dsn", "list", args.target, "--json"]))
            if item.get("isActive") is True
        ]
        if len(active) != 1 or not valid_dsn(active[0].get("dsn")):
            raise ValueError("ONE_VALID_US_DESTINATION_REQUIRED")
        dsn = active[0]["dsn"]
        client = session.client("secretsmanager")
        try:
            description = client.describe_secret(SecretId=arn)
            if description.get("DeletedDate") or not description.get("KmsKeyId"):
                raise ValueError("INVALID_DESTINATION_SECRET")
            try:
                current = client.get_secret_value(SecretId=arn)["SecretString"]
            except ClientError as error:
                if error.response["Error"]["Code"] != "ResourceNotFoundException":
                    raise
                current = None
            if current != dsn:
                client.put_secret_value(
                    SecretId=arn,
                    SecretString=dsn,
                    ClientRequestToken=hashlib.sha256(dsn.encode()).hexdigest(),
                )
            if client.get_secret_value(SecretId=arn)["SecretString"] != dsn:
                raise ValueError("DESTINATION_WRITE_UNCONFIRMED")
        finally:
            client.close()
        print(
            json.dumps(
                {
                    "status": "PASS",
                    "target": args.target,
                    "encrypted_destination_verified": True,
                    "credentials_printed": False,
                }
            )
        )
        return 0
    except Exception:  # noqa: BLE001 -- CLI/AWS exceptions can contain credentials or response bodies.
        print(
            json.dumps({"status": "FAIL", "reason": "SENTRY_DESTINATION_SETUP_FAILED"})
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
