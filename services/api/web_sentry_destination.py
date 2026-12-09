"""Configure the existing dev web's IaC-owned destination without exposing account tokens."""

import argparse
import hashlib
import json
import re
from typing import Any

import boto3  # type: ignore[import-untyped]
from app.error_reporting import valid_dsn
from botocore.exceptions import ClientError  # type: ignore[import-untyped]
from sentry_destination import cli_json, configure_project_privacy, items, target


def destination_secret(session: Any) -> str:
    if session.client("sts").get_caller_identity()["Account"] != "160885292760":
        raise ValueError("ONLY_EXISTING_DEV_ACCOUNT")
    stack = session.client("cloudformation").describe_stacks(
        StackName="CellWebErrorReporting"
    )["Stacks"][0]
    tags = {item["Key"]: item["Value"] for item in stack["Tags"]}
    if stack["StackStatus"] not in {"CREATE_COMPLETE", "UPDATE_COMPLETE"} or any(
        tags.get(k) != v
        for k, v in {"Project": "verimed", "Env": "dev", "Tenant": "a"}.items()
    ):
        raise ValueError("ONLY_STABLE_TAGGED_DEV_WEB")
    value = next(
        item["OutputValue"]
        for item in stack["Outputs"]
        if item["OutputKey"] == "SecretArn"
    )
    if not isinstance(value, str) or not re.fullmatch(
        r"arn:aws:secretsmanager:us-east-1:160885292760:secret:[A-Za-z0-9/_+=.@-]+",
        value,
    ):
        raise ValueError("INVALID_DESTINATION_BINDING")
    return value


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", type=target)
    parser.add_argument("--profile", default="default")
    parser.add_argument("--create-project", action="store_true")
    args = parser.parse_args()
    try:
        session = boto3.Session(profile_name=args.profile, region_name="us-east-1")
        arn = destination_secret(session)
        try:
            cli_json(["api", f"projects/{args.target}/"])
        except RuntimeError:
            if not args.create_project:
                raise
            cli_json(
                [
                    "project",
                    "create",
                    args.target + ":javascript-nextjs",
                    "--no-default-rules",
                    "--json",
                ]
            )
        configure_project_privacy(args.target)
        active = [
            item
            for item in items(cli_json(["dsn", "list", args.target, "--json"]))
            if item.get("isActive") is True
        ]
        if len(active) != 1 or not valid_dsn(active[0].get("dsn")):
            raise ValueError("ONE_VALID_US_PUBLIC_DESTINATION_REQUIRED")
        dsn = active[0]["dsn"]
        client = session.client("secretsmanager")
        try:
            metadata = client.describe_secret(SecretId=arn)
            if metadata.get("DeletedDate") or not metadata.get("KmsKeyId"):
                raise ValueError("ENCRYPTED_DESTINATION_REQUIRED")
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
                    "vendor_account_tokens_deployed": False,
                    "credentials_printed": False,
                }
            )
        )
        return 0
    except Exception:  # noqa: BLE001 -- never echo CLI credentials, DSNs, SDK errors or response bodies.
        print(
            json.dumps(
                {"status": "FAIL", "reason": "WEB_ERROR_DESTINATION_SETUP_FAILED"}
            )
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
