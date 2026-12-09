"""Real private-network service diagnostic. No clinical payloads or public test endpoint."""

import logging
import os
import re
from typing import Any, Literal

import boto3  # type: ignore[import-untyped]
import httpx
import structlog
from botocore.auth import SigV4Auth  # type: ignore[import-untyped]
from botocore.awsrequest import AWSRequest  # type: ignore[import-untyped]
from opentelemetry import trace

from .schemas import (
    ClassesResult,
    DrugQuery,
    LabelQuery,
    LabelsResult,
    NormalizationResult,
    RxCuiQuery,
    StrictModel,
)
from .telemetry import configure


class ProbeRequest(StrictModel):
    operation: Literal["normalize", "classes", "labels"]
    query: dict[str, object]
    mode: Literal["SIGNED", "UNSIGNED"] = "SIGNED"


def invoke(request: ProbeRequest) -> dict[str, object]:
    region, api, host, stage = (
        os.environ.get(name, "")
        for name in ("AWS_REGION", "CKS_API_ID", "CKS_PRIVATE_HOST", "CKS_STAGE")
    )
    if not api:
        return {"outcome": "UNCONFIGURED"}
    if (
        not re.fullmatch(r"[a-z0-9]{10}", api)
        or stage != "dev"
        or not re.fullmatch(
            r"vpce-[a-z0-9-]+\.execute-api\."
            + re.escape(region)
            + r"\.vpce\.amazonaws\.com",
            host,
        )
    ):
        raise ValueError("Invalid private service configuration")
    query_type = (
        DrugQuery
        if request.operation == "normalize"
        else RxCuiQuery
        if request.operation == "classes"
        else LabelQuery
    )
    query = query_type.model_validate(request.query)
    body = query.model_dump_json().encode()
    # Build separate URL components after the deployment-host allowlist check;
    # never interpolate an authority into a manually constructed URL.
    url = str(
        httpx.URL(scheme="https", host=host, path=f"/{stage}/{request.operation}")
    )
    # Route and sign the API's canonical Host while connecting only to the
    # validated endpoint DNS name. Both values come from deployed configuration.
    headers = {
        "Content-Type": "application/json",
        "x-apigw-api-id": api,
        "Host": f"{api}.execute-api.{region}.amazonaws.com",
    }
    if request.mode == "SIGNED":
        credentials = boto3.Session().get_credentials()
        if credentials is None:
            raise ValueError("Service credentials unavailable")
        signed = AWSRequest(method="POST", url=url, data=body, headers=headers)
        SigV4Auth(credentials.get_frozen_credentials(), "execute-api", region).add_auth(
            signed
        )
        headers = dict(signed.headers.items())
    with httpx.Client(timeout=25, follow_redirects=False, trust_env=False) as client:
        response = client.post(url, content=body, headers=headers)
    if response.status_code != 200:
        return {
            "outcome": "DENIED"
            if response.status_code in {401, 403}
            else "UNAVAILABLE",
            "http_status": response.status_code,
            "gateway_error": {
                "AccessDeniedException": "ACCESS_DENIED",
                "InvalidSignatureException": "INVALID_SIGNATURE",
                "IncompleteSignatureException": "INVALID_SIGNATURE",
                "MissingAuthenticationTokenException": "MISSING_AUTHENTICATION",
                "ForbiddenException": "FORBIDDEN",
            }.get(
                response.headers.get("x-amzn-errortype", "").split(":")[0], "UNKNOWN"
            ),
        }
    if len(response.content) > 2_000_000:
        raise ValueError("Reference response too large")
    model = (
        NormalizationResult
        if request.operation == "normalize"
        else ClassesResult
        if request.operation == "classes"
        else LabelsResult
    )
    result = model.model_validate_json(response.content)
    return {
        "outcome": "RECEIVED",
        "http_status": 200,
        "reference": result.model_dump(mode="json"),
    }


def handler(event: dict[str, object], context: Any) -> dict[str, object]:
    structlog.configure(processors=[structlog.processors.JSONRenderer()])
    for name in ("httpx", "httpcore", "botocore", "boto3"):
        logging.getLogger(name).setLevel(logging.WARNING)
    configure()
    try:
        request = ProbeRequest.model_validate(event)
        with trace.get_tracer("verimed.cks.connectivity").start_as_current_span(
            "cks.private.connectivity",
            record_exception=False,
            set_status_on_exception=False,
        ):
            result = invoke(request)
        structlog.get_logger().info(
            "private_reference_probe", outcome=result["outcome"]
        )
        return result
    except Exception:  # noqa: BLE001 -- do not serialize request bodies, SigV4 headers or provider errors.
        structlog.get_logger().error("private_reference_probe", outcome="UNAVAILABLE")
        return {"outcome": "UNAVAILABLE", "reason": "PRIVATE_REFERENCE_CHECK_FAILED"}
