"""Shared public-provider request budgets; counters contain no tenant or drug input."""

import asyncio
import os
import re
import time
from typing import Any, Literal, Protocol

import boto3  # type: ignore[import-untyped]
import structlog
from botocore.config import Config  # type: ignore[import-untyped]
from botocore.exceptions import BotoCoreError, ClientError  # type: ignore[import-untyped]
from opentelemetry import trace

Provider = Literal["RXNORM", "RXCLASS", "OPENFDA"]
tracer = trace.get_tracer("verimed.cks.quota")
logger = structlog.get_logger()


class QuotaFailure(RuntimeError):
    def __init__(self, exhausted: bool = False) -> None:
        self.reason = (
            "REFERENCE_QUOTA_EXHAUSTED" if exhausted else "REFERENCE_QUOTA_UNAVAILABLE"
        )
        super().__init__(self.reason)


class RequestQuota(Protocol):
    async def reserve(self, provider: Provider) -> None: ...


def configured_quota() -> "DynamoQuota":
    table = os.environ["CKS_QUOTA_TABLE"]
    if not re.fullmatch(r"[A-Za-z0-9_.-]{3,255}", table):
        raise ValueError("A shared quota table is required")
    return DynamoQuota(
        boto3.client(
            "dynamodb",
            config=Config(
                connect_timeout=2,
                read_timeout=2,
                retries={"max_attempts": 0},
            ),
        ),
        table,
    )


class DynamoQuota:
    """Conservative fixed windows; every HTTP attempt consumes its own reservation.

    Any rolling provider window intersects at most two fixed windows. Limits are
    below half the documented no-key allowance, leaving boundary headroom.
    TTL is garbage collection only; window identity enforces expiry immediately.
    """

    def __init__(self, client: Any, table: str) -> None:
        if not re.fullmatch(r"[A-Za-z0-9_.-]{3,255}", table):
            raise ValueError("A shared quota table is required")
        self.client = client
        self.table = table

    def reserve_at(self, provider: Provider, now: int) -> None:
        # This entry point is also exercised against a real table with a fixed
        # window by the concurrency probe. HTTP callers cannot supply the clock.
        if provider not in {"RXNORM", "RXCLASS", "OPENFDA"} or now < 0:
            raise ValueError("Invalid provider quota input")
        group = "OPENFDA" if provider == "OPENFDA" else "RXNAV"
        windows = ((60, 100), (86400, 400)) if group == "OPENFDA" else ((1, 8),)
        for seconds, limit in windows:
            window = now // seconds
            self.client.update_item(
                TableName=self.table,
                Key={"bucket": {"S": f"cks:quota:v1:{group}:{seconds}:{window}"}},
                UpdateExpression="SET #expiry = :expiry ADD #used :one",
                ConditionExpression="attribute_not_exists(#used) OR (#used >= :zero AND #used < :limit)",
                ExpressionAttributeNames={"#used": "used", "#expiry": "expires_at"},
                ExpressionAttributeValues={
                    ":one": {"N": "1"},
                    ":zero": {"N": "0"},
                    ":limit": {"N": str(limit)},
                    ":expiry": {"N": str((window + 1) * seconds + 172800)},
                },
                ReturnValues="NONE",
            )

    async def reserve(self, provider: Provider) -> None:
        if provider not in {"RXNORM", "RXCLASS", "OPENFDA"}:
            raise QuotaFailure()
        outcome = "UNAVAILABLE"
        with tracer.start_as_current_span(
            "cks.quota.reserve", record_exception=False, set_status_on_exception=False
        ) as span:
            span.set_attribute("quota.provider", provider)
            try:
                issued_at = int(time.time())
                await asyncio.to_thread(self.reserve_at, provider, issued_at)
                shortest_window = 60 if provider == "OPENFDA" else 1
                if int(time.time()) // shortest_window != issued_at // shortest_window:
                    # Never send using a permit delayed into a different window.
                    raise QuotaFailure()
                outcome = "ALLOWED"
            except ClientError as error:
                exhausted = (
                    error.response.get("Error", {}).get("Code")
                    == "ConditionalCheckFailedException"
                )
                outcome = "EXHAUSTED" if exhausted else "UNAVAILABLE"
                raise QuotaFailure(exhausted) from None
            except (BotoCoreError, OSError, ValueError, TypeError):
                outcome = "UNAVAILABLE"
                raise QuotaFailure() from None
            finally:
                span.set_attribute("quota.outcome", outcome)
                logger.info(
                    "cks_quota",
                    trace_id=format(span.get_span_context().trace_id, "032x"),
                    provider=provider,
                    outcome=outcome,
                    QuotaReservations=1,
                    _aws={
                        "Timestamp": int(time.time() * 1000),
                        "CloudWatchMetrics": [
                            {
                                "Namespace": "VeriMed/CKS",
                                "Dimensions": [["provider", "outcome"]],
                                "Metrics": [
                                    {"Name": "QuotaReservations", "Unit": "Count"}
                                ],
                            }
                        ],
                    },
                )
