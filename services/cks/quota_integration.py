"""Real DynamoDB quota contention probe; no clinical data or public-provider calls."""

import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import boto3  # type: ignore[import-untyped]
from botocore.config import Config  # type: ignore[import-untyped]
from botocore.exceptions import ClientError  # type: ignore[import-untyped]
from cks.quota import DynamoQuota, Provider


def verify() -> dict[str, Any]:
    session = boto3.Session(profile_name="default", region_name="us-east-1")
    account = session.client("sts").get_caller_identity()["Account"]
    stack = session.client("cloudformation").describe_stacks(StackName="CksQuotaProbe")[
        "Stacks"
    ][0]
    tags = {item["Key"]: item["Value"] for item in stack["Tags"]}
    if (
        account != "160885292760"
        or stack["StackStatus"] not in {"CREATE_COMPLETE", "UPDATE_COMPLETE"}
        or any(
            tags.get(k) != v
            for k, v in {
                "Project": "verimed",
                "Tenant": "a",
                "Env": "dev",
                "Purpose": "quota-probe",
            }.items()
        )
    ):
        raise ValueError("Only the authorized temporary dev quota probe may be used")
    table = {item["OutputKey"]: item["OutputValue"] for item in stack["Outputs"]}[
        "TableName"
    ]
    sdk = session.client(
        "dynamodb",
        config=Config(
            connect_timeout=3,
            read_timeout=5,
            retries={"max_attempts": 0},
            max_pool_connections=24,
        ),
    )
    quota = DynamoQuota(sdk, table)
    # Each execution owns fresh fixed windows within a fresh probe table.
    base = (int(time.time()) // 86400) * 86400

    def reserve(provider: Provider, timestamp: int) -> bool:
        try:
            quota.reserve_at(provider, timestamp)
            return True
        except ClientError as error:
            if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise
            return False

    try:
        with ThreadPoolExecutor(max_workers=20) as pool:
            rxnav = list(
                pool.map(
                    lambda i: reserve("RXNORM" if i % 2 else "RXCLASS", base + 7200),
                    range(40),
                )
            )
            next_second = list(
                pool.map(lambda _: reserve("RXNORM", base + 7201), range(20))
            )
            minute = list(
                pool.map(lambda _: reserve("OPENFDA", base + 8000), range(120))
            )
            daily: list[bool] = []
            for offset in range(5):
                daily.extend(
                    pool.map(
                        lambda _, offset=offset: reserve(
                            "OPENFDA", base + 86400 + 12000 + offset * 60
                        ),
                        range(90),
                    )
                )
        passed = (
            sum(rxnav) == 8
            and sum(next_second) == 8
            and sum(minute) == 100
            and sum(daily) == 400
        )
        return {
            "status": "PASS" if passed else "FAIL",
            "verified_at": datetime.now(UTC).isoformat(),
            "shared_rxnav_allowed": sum(rxnav),
            "shared_rxnav_denied": len(rxnav) - sum(rxnav),
            "next_second_allowed_without_ttl_cleanup": sum(next_second),
            "openfda_minute_allowed": sum(minute),
            "openfda_minute_denied": len(minute) - sum(minute),
            "openfda_daily_allowed": sum(daily),
            "openfda_daily_denied": len(daily) - sum(daily),
            "real_dynamodb": True,
            "public_provider_requests": 0,
            "estimated_cost_usd_upper_bound": 0.01,
        }
    finally:
        sdk.close()


if __name__ == "__main__":
    print("Estimated probe spend: less than $0.01; no public-provider requests.")
    try:
        report = verify()
    except Exception:  # noqa: BLE001 -- SDK exceptions can contain resource/configuration details.
        report = {"status": "FAIL", "reason": "QUOTA_PROBE_FAILED"}
    Path("docs/cks-quota-verification.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(report))
    raise SystemExit(0 if report["status"] == "PASS" else 1)
