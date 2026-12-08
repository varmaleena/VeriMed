"""Data API transport doubles only; real SQL/concurrency is checked separately."""

import hashlib
from typing import Any
from uuid import uuid4

import pytest
from app.idempotency import (
    Admission,
    DataApiMutationStore,
    MutationReceipt,
    MutationScope,
    StoreUnavailable,
)


class Database:
    def __init__(self) -> None:
        self.commit_uncertain = False
        self.rollback = False
        self.inserted = True
        self.rows: list[dict[str, Any]] = []
        self.calls: list[dict[str, Any]] = []

    def begin_transaction(self, **kwargs: Any) -> dict[str, str]:
        return {"transactionId": "unit"}

    def execute_statement(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        if kwargs["sql"].startswith("INSERT"):
            rows: list[dict[str, Any]] = [{"id": str(uuid4())}] if self.inserted else []
        elif kwargs["sql"].startswith("SELECT operation_id"):
            rows = self.rows
        elif kwargs["sql"].startswith("UPDATE"):
            rows = [{"id": str(uuid4())}]
        else:
            rows = []
        names = list(rows[0]) if rows else []

        def native(value: Any) -> dict[str, Any]:
            if value is None:
                return {"isNull": True}
            return {
                "booleanValue"
                if isinstance(value, bool)
                else "longValue"
                if isinstance(value, int)
                else "stringValue": value
            }

        return {
            "columnMetadata": [{"name": name} for name in names],
            "records": [[native(row[name]) for name in names] for row in rows],
        }

    def commit_transaction(self, **kwargs: Any) -> None:
        if self.commit_uncertain:
            raise RuntimeError("unit-private-marker")

    def rollback_transaction(self, **kwargs: Any) -> None:
        self.rollback = True


def store(client: Database) -> DataApiMutationStore:
    return DataApiMutationStore(
        client, {"resourceArn": "unit", "secretArn": "unit", "database": "unit"}
    )


def scope() -> MutationScope:
    return MutationScope(uuid4(), "a" * 64, "encounter.import", "b" * 64)


def test_uncertain_reservation_commit_never_returns_ownership() -> None:
    client = Database()
    client.commit_uncertain = True
    with pytest.raises(StoreUnavailable) as error:
        store(client).acquire(scope(), "c" * 64)
    assert client.rollback and "unit-private-marker" not in str(error.value)


@pytest.mark.parametrize(
    "state,stale,expected",
    [
        ("PENDING", False, "PENDING"),
        ("PENDING", True, "UNKNOWN"),
        ("UNKNOWN", False, "UNKNOWN"),
        ("COMPLETED", False, "REPLAY"),
    ],
)
def test_existing_and_stale_requests_never_receive_new_ownership(
    state: str, stale: bool, expected: str
) -> None:
    client = Database()
    client.inserted = False
    client.rows = [
        {
            "id": str(uuid4()),
            "request_hash": "c" * 64,
            "state": state,
            "stale": stale,
            "resource": str(uuid4()),
            "outcome": "ACCEPTED",
            "http_status": 202,
        }
    ]
    admission = store(client).acquire(scope(), "c" * 64)
    assert admission.state == expected and admission.owner is None


def test_completion_is_owned_and_uncertain_commit_does_not_acknowledge() -> None:
    client = Database()
    backend = store(client)
    context = scope()
    admission = backend.acquire(context, "c" * 64)
    assert admission.owner is not None and str(admission.owner) not in repr(admission)
    receipt = MutationReceipt(
        operation_id=admission.operation_id, resource_id=uuid4(), state="ACCEPTED"
    )
    client.commit_uncertain = True
    with pytest.raises(StoreUnavailable):
        backend.complete(context, admission, receipt, 202)
    update = next(call for call in client.calls if call["sql"].startswith("UPDATE"))
    values = {p["name"]: p["value"] for p in update["parameters"]}
    assert (
        values["owner"]["stringValue"]
        == hashlib.sha256(admission.owner.bytes).hexdigest()
    )
    assert client.rollback
    with pytest.raises(StoreUnavailable):
        backend.complete(
            context, Admission("REPLAY", admission.operation_id), receipt, 202
        )
