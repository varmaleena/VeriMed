"""Durable at-most-once command admission; only non-clinical receipts are replayed."""

import hashlib
import re
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol
from uuid import UUID, uuid4

import structlog
from botocore.exceptions import ClientError  # type: ignore[import-untyped]
from opentelemetry import trace
from pydantic import BaseModel, ConfigDict

from app.database import begin_transaction
from app.idempotency_sql import COMPLETE, READ, RESERVE, UNKNOWN

tracer = trace.get_tracer("verimed.idempotency")
logger = structlog.get_logger()


class MutationReceipt(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    operation_id: UUID
    resource_id: UUID
    state: Literal["ACCEPTED", "COMPLETED"]


@dataclass(frozen=True)
class MutationScope:
    tenant_id: UUID
    actor_hash: str
    operation: str
    key_hash: str

    def __post_init__(self) -> None:
        if not re.fullmatch(r"[a-z][a-z0-9_.]{0,63}", self.operation) or any(
            not re.fullmatch(r"[a-f0-9]{64}", value)
            for value in (self.actor_hash, self.key_hash)
        ):
            raise ValueError("Invalid command scope")


@dataclass(frozen=True)
class Admission:
    state: Literal["ACQUIRED", "REPLAY", "CONFLICT", "PENDING", "UNKNOWN"]
    operation_id: UUID
    owner: UUID | None = field(default=None, repr=False)
    receipt: MutationReceipt | None = None
    http_status: int | None = None


class StoreUnavailable(RuntimeError):
    def __init__(self) -> None:
        super().__init__("IDEMPOTENCY_UNAVAILABLE")


class MutationStore(Protocol):
    def acquire(self, scope: MutationScope, request_hash: str) -> Admission: ...
    def complete(
        self,
        scope: MutationScope,
        admission: Admission,
        receipt: MutationReceipt,
        status: int,
    ) -> None: ...
    def unknown(self, scope: MutationScope, admission: Admission) -> None: ...


def fingerprint(method: str, path: str, query: bytes, body: bytes) -> str:
    digest = hashlib.sha256()
    for value in (method.encode(), path.encode(), query, body):
        digest.update(len(value).to_bytes(8, "big"))
        digest.update(value)
    return digest.hexdigest()


def observe(outcome: str) -> None:
    if outcome not in {
        "ACQUIRED",
        "REPLAY",
        "CONFLICT",
        "PENDING",
        "UNKNOWN",
        "REJECTED",
        "UNAVAILABLE",
    }:
        outcome = "UNAVAILABLE"
    logger.info(
        "mutation_idempotency",
        outcome=outcome,
        MutationRequests=1,
        _aws={
            "Timestamp": int(time.time() * 1000),
            "CloudWatchMetrics": [
                {
                    "Namespace": "VeriMed/Idempotency",
                    "Dimensions": [["outcome"]],
                    "Metrics": [{"Name": "MutationRequests", "Unit": "Count"}],
                }
            ],
        },
    )


class DataApiMutationStore:
    def __init__(self, client: Any, connection: dict[str, str]) -> None:
        self.client, self.connection = client, dict(connection)

    @contextmanager
    def transaction(self, scope: MutationScope) -> Iterator[str]:
        tx = begin_transaction(self.client, self.connection)
        finish = {key: self.connection[key] for key in ("resourceArn", "secretArn")}
        finish["transactionId"] = tx
        try:
            self.execute(tx, "SET LOCAL ROLE verimed_mutation")
            self.execute(tx, "SET LOCAL lock_timeout = '2s'")
            self.execute(tx, "SET LOCAL statement_timeout = '5s'")
            self.execute(
                tx,
                "SELECT set_config('app.tenant_id',:tenant,true) AS tenant_context,set_config('app.actor_hash',:actor,true) AS actor_context",
                tenant=str(scope.tenant_id),
                actor=scope.actor_hash,
            )
            yield tx
            self.client.commit_transaction(**finish)
        except Exception:
            try:
                self.client.rollback_transaction(**finish)
            except Exception:  # noqa: BLE001 -- no provider payloads; an uncertain commit never grants admission.
                logger.error("mutation_rollback_unconfirmed")
            raise

    def execute(self, tx: str, sql: str, **values: str | int) -> list[dict[str, Any]]:
        try:
            result = self.client.execute_statement(
                **self.connection,
                transactionId=tx,
                sql=sql,
                parameters=[
                    {
                        "name": key,
                        "value": {"longValue": value}
                        if isinstance(value, int)
                        else {"stringValue": value},
                    }
                    for key, value in values.items()
                ],
                formatRecordsAs="NONE",
                includeResultMetadata=True,
            )
        except ClientError as error:
            message = error.response.get("Error", {}).get("Message", "").lower()
            category = next(
                (
                    code
                    for marker, code in (
                        ("permission denied", "PERMISSION_DENIED"),
                        ("row-level security", "RLS_DENIED"),
                        ("syntax error", "SQL_SYNTAX"),
                        ("cannot cast", "TYPE_MISMATCH"),
                        ("timeout", "TIMEOUT"),
                        ("does not exist", "MISSING_OBJECT"),
                    )
                    if marker in message
                ),
                "DATABASE_UNAVAILABLE",
            )
            logger.error("mutation_database_unavailable", category=category)
            raise
        records = result.get("records", [])
        if not records:
            return []
        names = [item["name"] for item in result.get("columnMetadata", [])]
        if not names or len(set(names)) != len(names):
            raise StoreUnavailable()
        rows: list[dict[str, Any]] = []
        for record in records:
            if len(record) != len(names):
                raise StoreUnavailable()
            row: dict[str, Any] = {}
            for name, value in zip(names, record, strict=True):
                if value.get("isNull"):
                    row[name] = None
                else:
                    fields = [
                        value[k]
                        for k in (
                            "stringValue",
                            "longValue",
                            "doubleValue",
                            "booleanValue",
                        )
                        if k in value
                    ]
                    if len(fields) != 1:
                        raise StoreUnavailable()
                    row[name] = fields[0]
            rows.append(row)
        return rows

    @staticmethod
    def keys(scope: MutationScope) -> dict[str, str]:
        return {
            "tenant": str(scope.tenant_id),
            "actor": scope.actor_hash,
            "operation": scope.operation,
            "key": scope.key_hash,
        }

    def acquire(self, scope: MutationScope, request_hash: str) -> Admission:
        if not re.fullmatch(r"[a-f0-9]{64}", request_hash):
            raise ValueError("Invalid request fingerprint")
        owner, operation_id = uuid4(), uuid4()
        try:
            with (
                tracer.start_as_current_span(
                    "database.mutation.acquire",
                    record_exception=False,
                    set_status_on_exception=False,
                ),
                self.transaction(scope) as tx,
            ):
                inserted = self.execute(
                    tx,
                    RESERVE,
                    **self.keys(scope),
                    request=request_hash,
                    owner=hashlib.sha256(owner.bytes).hexdigest(),
                    id=str(operation_id),
                )
                if inserted:
                    result = Admission("ACQUIRED", operation_id, owner=owner)
                else:
                    rows = self.execute(
                        tx,
                        READ,
                        **self.keys(scope),
                    )
                    if len(rows) != 1:
                        raise StoreUnavailable()
                    row = rows[0]
                    operation_id = UUID(row["id"])
                    if row["request_hash"] != request_hash:
                        result = Admission("CONFLICT", operation_id)
                    elif row["state"] == "COMPLETED":
                        receipt = MutationReceipt(
                            operation_id=operation_id,
                            resource_id=UUID(row["resource"]),
                            state=row["outcome"],
                        )
                        if row["http_status"] not in {200, 201, 202}:
                            raise StoreUnavailable()
                        result = Admission(
                            "REPLAY",
                            operation_id,
                            receipt=receipt,
                            http_status=row["http_status"],
                        )
                    else:
                        result = Admission(
                            "UNKNOWN"
                            if row["state"] == "UNKNOWN" or row["stale"]
                            else "PENDING",
                            operation_id,
                        )
            return result  # Return ownership only after the reservation commit is confirmed.
        except Exception:  # noqa: BLE001 -- never expose provider/SQL input or uncertain commits.
            raise StoreUnavailable() from None

    def complete(
        self,
        scope: MutationScope,
        admission: Admission,
        receipt: MutationReceipt,
        status: int,
    ) -> None:
        if (
            admission.owner is None
            or receipt.operation_id != admission.operation_id
            or status not in {200, 201, 202}
        ):
            raise StoreUnavailable()
        try:
            with (
                tracer.start_as_current_span(
                    "database.mutation.complete",
                    record_exception=False,
                    set_status_on_exception=False,
                ),
                self.transaction(scope) as tx,
            ):
                rows = self.execute(
                    tx,
                    COMPLETE,
                    **self.keys(scope),
                    resource=str(receipt.resource_id),
                    outcome=receipt.state,
                    status=status,
                    owner=hashlib.sha256(admission.owner.bytes).hexdigest(),
                    id=str(admission.operation_id),
                )
                if len(rows) != 1:
                    raise StoreUnavailable()
        except Exception:  # noqa: BLE001 -- completion uncertainty must not produce a success acknowledgement.
            raise StoreUnavailable() from None

    def unknown(self, scope: MutationScope, admission: Admission) -> None:
        if admission.owner is None:
            return
        try:
            with self.transaction(scope) as tx:
                self.execute(
                    tx,
                    UNKNOWN,
                    **self.keys(scope),
                    owner=hashlib.sha256(admission.owner.bytes).hexdigest(),
                )
        except Exception:  # noqa: BLE001 -- a retained PENDING tombstone also prevents re-execution.
            logger.error("mutation_outcome_unconfirmed")
