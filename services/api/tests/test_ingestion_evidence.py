"""Negative and boundary checks; no fixtures enter product paths."""

from typing import Any
from uuid import UUID

import pytest
from app import main
from app.ingestion.evidence import MAX_AUDIO_RANGE, EvidenceUnavailable, parse_range
from app.ingestion.healthscribe import BoundAudio
from app.ingestion.jobs import GenerateRequest, JobStore
from app.ingestion.normalizer import NormalizedScribe
from app.ingestion.persistence import SourceBinding, persist_scribe
from app.ingestion.storage import OutputReceipt
from fastapi.testclient import TestClient


@pytest.mark.parametrize(
    "header",
    ["bytes=-5", "bytes=0-1,3-4", "bytes=999-", "bytes=4-1", "bytes=x-y", "other=1-2"],
)
def test_bad_ranges_are_rejected(header: str) -> None:
    with pytest.raises(EvidenceUnavailable):
        parse_range(header, 100)


def test_audio_ranges_are_bounded_and_initial_request_is_explicit() -> None:
    assert parse_range("bytes=0-", MAX_AUDIO_RANGE * 3) == (0, MAX_AUDIO_RANGE - 1, 206)
    assert parse_range("bytes=90-", 100) == (90, 99, 206)
    assert parse_range(None, 100) == (0, 99, 200)
    with pytest.raises(EvidenceUnavailable):
        parse_range(None, MAX_AUDIO_RANGE + 1)


@pytest.mark.parametrize(
    "path",
    [
        "/ingestion/00000000-0000-0000-0000-000000000001",
        "/encounters/00000000-0000-0000-0000-000000000001",
        "/encounters/00000000-0000-0000-0000-000000000001/audio",
    ],
)
def test_new_reads_deny_anonymous_before_storage(
    monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    def forbidden(service: str) -> Any:
        pytest.fail("Unauthenticated read reached AWS")

    monkeypatch.setattr(main, "aws_client", forbidden)
    with TestClient(main.app) as client:
        response = client.get(path)
    assert response.status_code == 401


class Database:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.rolled_back = False

    def begin_transaction(self, **kwargs: Any) -> dict[str, str]:
        return {"transactionId": "unit"}

    def execute_statement(self, **kwargs: Any) -> dict[str, str]:
        self.calls.append(kwargs)
        return {"formattedRecords": "[]"}

    def commit_transaction(self, **kwargs: Any) -> None:
        pass

    def rollback_transaction(self, **kwargs: Any) -> None:
        self.rolled_back = True


def test_job_transactions_set_role_and_local_tenant_before_data_access() -> None:
    db = Database()
    tenant = UUID(int=7)
    store = JobStore(
        db,
        {"resourceArn": "unit", "secretArn": "unit", "database": "unit"},
        tenant,
        "verimed_api",
    )
    assert store.status(UUID(int=1)) is None
    assert db.calls[0]["sql"] == "SET LOCAL ROLE verimed_api"
    assert db.calls[3]["sql"].startswith("SELECT set_config")
    assert db.calls[3]["parameters"] == [
        {"name": "tenant", "value": {"stringValue": str(tenant)}}
    ]


def test_job_rollback_does_not_suppress_original_failure() -> None:
    db = Database()
    store = JobStore(
        db,
        {"resourceArn": "unit", "secretArn": "unit"},
        UUID(int=1),
        "verimed_ingestion",
    )
    with pytest.raises(ValueError, match="unit-failure"), store.transaction():
        raise ValueError("unit-failure")
    assert db.rolled_back


def test_foreign_source_is_denied_before_any_transaction() -> None:
    db = Database()
    store = JobStore(
        db,
        {"resourceArn": "unit", "secretArn": "unit"},
        UUID(int=1),
        "verimed_ingestion",
    )
    source = SourceBinding(
        audio=BoundAudio(
            tenant_id=UUID(int=2), encounter_id=UUID(int=3), sha256="a" * 64, channels=2
        ),
        input_version_id="v1",
        duration_ms=10,
    )
    with pytest.raises(ValueError, match="TENANT_SCOPE_MISMATCH"):
        persist_scribe(
            store,
            source,
            NormalizedScribe.model_construct(),
            OutputReceipt(key="unit", version_id="unit", sha256="a" * 64, bytes=1),
        )
    assert not db.calls


def test_admission_disallows_unsupported_modes_and_identifier_urls() -> None:
    from pydantic import ValidationError

    for value in [
        {"patient_id": "https://other.example"},
        {"patient_id": "p1", "mode": "injected"},
        {"patient_id": "p1", "tenant_id": str(UUID(int=2))},
    ]:
        with pytest.raises(ValidationError):
            GenerateRequest.model_validate(value)


def test_status_accepts_postgresql_timestamp_text_and_returns_aware_datetimes() -> None:
    class Dates(Database):
        def execute_statement(self, **kwargs: Any) -> dict[str, str]:
            if kwargs["sql"].startswith("SELECT id::text,stage,mode,created_at"):
                import json

                return {
                    "formattedRecords": json.dumps(
                        [
                            {
                                "id": str(UUID(int=1)),
                                "stage": "PLANNING",
                                "mode": "organic",
                                "created_at": "2026-12-10 17:00:00.123+00",
                                "updated_at": "2026-12-10 17:00:00.123+00",
                                "failure_reason": None,
                                "usage": {},
                            }
                        ]
                    )
                }
            return super().execute_statement(**kwargs)

    store = JobStore(
        Dates(),
        {"resourceArn": "unit", "secretArn": "unit"},
        UUID(int=1),
        "verimed_api",
    )
    result = store.status(UUID(int=1))
    assert result and result.created_at.utcoffset() is not None
    assert "2026-12-10T17:00:00.123000Z" in result.model_dump_json()
