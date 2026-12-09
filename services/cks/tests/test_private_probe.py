from typing import Any, Self

import httpx
import pytest
from cks import private_probe
from cks.private_probe import ProbeRequest
from pydantic import ValidationError


def test_probe_is_unconfigured_without_an_api_binding(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("CKS_API_ID", raising=False)
    assert private_probe.invoke(
        ProbeRequest(operation="normalize", query={"drug_text": "metformin"})
    ) == {"outcome": "UNCONFIGURED"}


def test_probe_rejects_endpoint_override_and_tenant_payload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AWS_REGION", "us-east-1")
    monkeypatch.setenv("CKS_API_ID", "abc1234567")
    monkeypatch.setenv("CKS_STAGE", "dev")
    monkeypatch.setenv("CKS_PRIVATE_HOST", "evil.invalid")
    with pytest.raises(ValueError):
        private_probe.invoke(
            ProbeRequest(operation="normalize", query={"drug_text": "metformin"})
        )
    with pytest.raises(ValidationError):
        ProbeRequest.model_validate(
            {"operation": "normalize", "query": {}, "tenant_id": "untrusted"}
        )


def test_unsigned_diagnostic_preserves_real_denial_without_response_body(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AWS_REGION", "us-east-1")
    monkeypatch.setenv("CKS_API_ID", "abc1234567")
    monkeypatch.setenv("CKS_STAGE", "dev")
    monkeypatch.setenv(
        "CKS_PRIVATE_HOST", "vpce-0123-example.execute-api.us-east-1.vpce.amazonaws.com"
    )

    class Response:
        status_code = 403

        def __init__(self) -> None:
            self.headers = {"x-amzn-errortype": "unit-private-marker"}

    class Http:
        def __init__(self, **kwargs: Any) -> None:
            assert kwargs["follow_redirects"] is False
            assert kwargs["trust_env"] is False

        def __enter__(self) -> Self:
            return self

        def __exit__(self, *args: object) -> None:
            pass

        def post(self, url: str, **kwargs: Any) -> Response:
            assert "Authorization" not in kwargs["headers"]
            assert kwargs["headers"]["x-apigw-api-id"] == "abc1234567"
            assert (
                kwargs["headers"]["Host"]
                == "abc1234567.execute-api.us-east-1.amazonaws.com"
            )
            return Response()

    monkeypatch.setattr(httpx, "Client", Http)
    assert private_probe.invoke(
        ProbeRequest(
            operation="normalize", query={"drug_text": "metformin"}, mode="UNSIGNED"
        )
    ) == {"outcome": "DENIED", "http_status": 403, "gateway_error": "UNKNOWN"}
