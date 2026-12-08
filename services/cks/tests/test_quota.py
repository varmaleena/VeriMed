"""Quota transport failures are unit-only doubles; real contention has its own AWS probe."""

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from botocore.exceptions import ClientError  # type: ignore[import-untyped]
from cks import quota as quota_module
from cks.client import KnowledgeClient
from cks.quota import DynamoQuota, Provider, QuotaFailure, configured_quota
from cks.schemas import ClassesResult, LabelsResult, NormalizationResult


class Unavailable:
    def __init__(self, code: str) -> None:
        self.code = code

    def update_item(self, **kwargs: Any) -> None:
        raise ClientError(
            {"Error": {"Code": self.code, "Message": "unit-private-marker"}},
            "UpdateItem",
        )


@pytest.mark.parametrize("provider", ["RXNORM", "RXCLASS", "OPENFDA"])
@pytest.mark.parametrize(
    "code,reason",
    [
        ("ConditionalCheckFailedException", "REFERENCE_QUOTA_EXHAUSTED"),
        ("AccessDeniedException", "REFERENCE_QUOTA_UNAVAILABLE"),
        ("ProvisionedThroughputExceededException", "REFERENCE_QUOTA_UNAVAILABLE"),
    ],
)
def test_quota_failure_blocks_http_and_discards_error_payload(
    provider: Provider, code: str, reason: str, capsys: pytest.CaptureFixture[str]
) -> None:
    calls: list[str] = []

    def unexpected(request: httpx.Request) -> httpx.Response:
        calls.append("unexpected")
        raise AssertionError("HTTP must not run without a reservation")

    async def run() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(unexpected)) as http:
            client = KnowledgeClient(
                http, quota=DynamoQuota(Unavailable(code), "unit-quota")
            )
            result: NormalizationResult | ClassesResult | LabelsResult
            if provider == "RXNORM":
                result = await client.normalize_drug("metformin 500 mg tablet")
            elif provider == "RXCLASS":
                result = await client.drug_classes("12345")
            else:
                result = await client.label_sections("12345", ["warnings"])
            assert result.status == "UNVERIFIED" and result.reason == reason
            assert "unit-private-marker" not in result.model_dump_json()

    asyncio.run(run())
    assert calls == []
    assert "unit-private-marker" not in capsys.readouterr().out


def test_every_http_retry_requires_new_reservation() -> None:
    class Quota:
        def __init__(self) -> None:
            self.calls = 0

        async def reserve(self, provider: Provider) -> None:
            self.calls += 1
            if self.calls > 1:
                raise QuotaFailure(True)

    http_calls: list[str] = []

    def unavailable(request: httpx.Request) -> httpx.Response:
        http_calls.append("attempt")
        return httpx.Response(503, json={})

    async def run() -> None:
        quota = Quota()
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(unavailable)
        ) as http:
            result = await KnowledgeClient(http, quota=quota).normalize_drug(
                "metformin"
            )
        assert (
            result.status == "UNVERIFIED"
            and result.reason == "REFERENCE_QUOTA_EXHAUSTED"
        )
        assert quota.calls == 2 and len(http_calls) == 1

    asyncio.run(run())


def test_rxnorm_and_rxclass_use_same_bucket_and_no_query_fields() -> None:
    class Recorder:
        def __init__(self) -> None:
            self.calls: list[dict[str, Any]] = []

        def update_item(self, **kwargs: Any) -> None:
            self.calls.append(kwargs)

    sdk = Recorder()
    quota = DynamoQuota(sdk, "unit-quota")
    quota.reserve_at("RXNORM", 120)
    quota.reserve_at("RXCLASS", 120)
    assert sdk.calls[0]["Key"] == sdk.calls[1]["Key"]
    assert "unit-private-marker" not in json.dumps(sdk.calls)
    with pytest.raises(ValueError):
        DynamoQuota(sdk, "https://invalid.example")


def test_worker_without_shared_quota_configuration_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from cks.bridge import RpcRequest, bounded_collect

    monkeypatch.delenv("CKS_QUOTA_TABLE", raising=False)
    with pytest.raises(KeyError):
        configured_quota()
    result = asyncio.run(
        bounded_collect(
            RpcRequest(operation="normalize", query={"drug_text": "metformin"})
        )
    )
    assert result == {"status": "UNVERIFIED", "reason": "REFERENCE_WORKER_UNAVAILABLE"}


def test_delayed_reservation_cannot_be_used_in_a_later_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ticks = iter([120, 121])
    monkeypatch.setattr(
        quota_module, "time", SimpleNamespace(time=lambda: next(ticks, 121))
    )

    class Sdk:
        def update_item(self, **kwargs: Any) -> None:
            pass

    with pytest.raises(QuotaFailure) as failure:
        asyncio.run(DynamoQuota(Sdk(), "unit-quota").reserve("RXNORM"))
    assert failure.value.reason == "REFERENCE_QUOTA_UNAVAILABLE"
