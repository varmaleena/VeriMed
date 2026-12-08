"""Authenticated receipt-only mutation middleware for explicitly declared commands."""

import asyncio
import hashlib
import json
from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from typing import Any, cast
from uuid import UUID

from fastapi import Request, Response
from fastapi.routing import APIRoute, iter_route_contexts
from pydantic import BaseModel, ConfigDict, Field
from starlette.responses import JSONResponse
from starlette.routing import Match
from starlette.types import ASGIApp, Receive, Scope, Send

from app.idempotency import (
    MutationReceipt,
    MutationScope,
    MutationStore,
    fingerprint,
    logger,
    observe,
    tracer,
)

MAX_REQUEST_BYTES = 1_048_576


@dataclass(frozen=True)
class MutationIdentity:
    tenant_id: UUID
    subject: str


class MutationPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation: str = Field(pattern=r"^[a-z][a-z0-9_.]{0,63}$")
    action: str = Field(pattern=r"^[A-Z][A-Za-z0-9]{0,63}$")


def problem(
    status: int, code: str, *, operation_id: UUID | None = None
) -> JSONResponse:
    content: dict[str, object] = {
        "type": "about:blank",
        "title": code,
        "status": status,
    }
    if operation_id is not None:
        content["operation_id"] = str(operation_id)
    return JSONResponse(
        content,
        status_code=status,
        media_type="application/problem+json",
        headers={"Cache-Control": "no-store"},
    )


def receipt_response(receipt: MutationReceipt, status: int, replay: bool) -> Response:
    body = json.dumps(
        receipt.model_dump(mode="json"), sort_keys=True, separators=(",", ":")
    )
    return Response(
        body,
        status_code=status,
        media_type="application/json",
        headers={
            "Cache-Control": "no-store",
            "Idempotency-Replayed": str(replay).lower(),
        },
    )


class IdempotentRoute(APIRoute):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        mutating = bool(
            {method.upper() for method in (kwargs.get("methods") or {"GET"})}
            & {"POST", "PUT", "PATCH", "DELETE"}
        )
        self.mutation_policy: MutationPolicy | None = None
        if mutating:
            extra = dict(kwargs.get("openapi_extra") or {})
            self.mutation_policy = MutationPolicy.model_validate(
                extra.get("x-verimed-idempotency")
            )
            extra["parameters"] = [
                *[
                    parameter
                    for parameter in extra.get("parameters", [])
                    if not (
                        parameter.get("in") == "header"
                        and parameter.get("name", "").lower() == "idempotency-key"
                    )
                ],
                {
                    "in": "header",
                    "name": "Idempotency-Key",
                    "required": True,
                    "description": "A fresh UUIDv4 per intended command. Retry with the same key and exact request bytes; never replace a key to bypass an uncertain outcome.",
                    "schema": {"type": "string", "format": "uuid"},
                },
            ]
            kwargs["openapi_extra"] = extra
            kwargs["response_model"] = MutationReceipt
        super().__init__(*args, **kwargs)

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        original = super().get_route_handler()
        policy = self.mutation_policy
        if policy is None:
            return original

        async def handle(request: Request) -> Response:
            # This fresh authorization runs before receipt lookup, including replays.
            guard = getattr(request.app.state, "mutation_authorize", None)
            store: MutationStore | None = getattr(
                request.app.state, "mutation_store", None
            )
            if guard is None:
                return problem(503, "MUTATION_AUTHORIZATION_UNAVAILABLE")
            identity = await guard(request, policy.action)
            if not isinstance(identity, MutationIdentity):
                return problem(503, "MUTATION_AUTHORIZATION_UNAVAILABLE")
            if store is None:
                return problem(503, "IDEMPOTENCY_UNAVAILABLE")
            try:
                values = request.headers.getlist("idempotency-key")
                if len(values) != 1 or len(values[0]) > 36:
                    raise ValueError
                key = UUID(values[0])
                if key.version != 4 or str(key) != values[0].lower():
                    raise ValueError
            except ValueError:
                observe("REJECTED")
                return problem(400, "INVALID_IDEMPOTENCY_KEY")
            if request.headers.get("content-encoding", "identity") != "identity":
                return problem(415, "ENCODED_MUTATION_UNSUPPORTED")
            body = bytearray()
            async for chunk in request.stream():
                if len(body) + len(chunk) > MAX_REQUEST_BYTES:
                    observe("REJECTED")
                    return problem(413, "MUTATION_REQUEST_TOO_LARGE")
                body.extend(chunk)
            payload = bytes(body)
            scope = MutationScope(
                identity.tenant_id,
                hashlib.sha256(identity.subject.encode()).hexdigest(),
                policy.operation,
                hashlib.sha256(key.bytes).hexdigest(),
            )
            digest = fingerprint(
                request.method,
                request.url.path,
                request.scope.get("query_string", b""),
                payload,
            )
            with tracer.start_as_current_span(
                "api.mutation.idempotency",
                record_exception=False,
                set_status_on_exception=False,
            ):
                try:
                    admission = await asyncio.to_thread(store.acquire, scope, digest)
                except Exception:  # noqa: BLE001 -- unconfirmed admission must never run the handler.
                    observe("UNAVAILABLE")
                    return problem(503, "IDEMPOTENCY_UNAVAILABLE")
                observe(admission.state)
                if admission.state == "REPLAY":
                    if admission.receipt is None or admission.http_status not in {
                        200,
                        201,
                        202,
                    }:
                        return problem(503, "IDEMPOTENCY_UNAVAILABLE")
                    return receipt_response(
                        admission.receipt, admission.http_status, True
                    )
                if admission.state == "CONFLICT":
                    return problem(409, "IDEMPOTENCY_KEY_CONFLICT")
                if admission.state in {"PENDING", "UNKNOWN"}:
                    result = problem(
                        409 if admission.state == "PENDING" else 503,
                        "MUTATION_IN_PROGRESS"
                        if admission.state == "PENDING"
                        else "MUTATION_OUTCOME_UNKNOWN",
                        operation_id=admission.operation_id,
                    )
                    if admission.state == "PENDING":
                        result.headers["Retry-After"] = "5"
                    return result
                if admission.state != "ACQUIRED" or admission.owner is None:
                    return problem(503, "IDEMPOTENCY_UNAVAILABLE")
                request.state.mutation_operation_id = admission.operation_id

                async def receive() -> dict[str, Any]:
                    return {"type": "http.request", "body": payload, "more_body": False}

                bounded = Request(request.scope, receive=receive)
                try:
                    response = await original(bounded)
                    if response.status_code not in {200, 201, 202}:
                        await asyncio.to_thread(store.unknown, scope, admission)
                        return problem(
                            response.status_code
                            if 400 <= response.status_code < 500
                            else 503,
                            "MUTATION_REJECTED"
                            if 400 <= response.status_code < 500
                            else "MUTATION_OUTCOME_UNKNOWN",
                            operation_id=admission.operation_id,
                        )
                    raw = bytes(cast(Any, response).body)
                    if len(raw) > 2048:
                        raise ValueError("Invalid operation receipt")
                    receipt = MutationReceipt.model_validate_json(raw)
                    if receipt.operation_id != admission.operation_id:
                        raise ValueError("Invalid operation receipt")
                    await asyncio.to_thread(
                        store.complete, scope, admission, receipt, response.status_code
                    )
                    return receipt_response(receipt, response.status_code, False)
                except Exception:  # noqa: BLE001 -- never log command payloads or retry an uncertain effect.
                    try:
                        await asyncio.to_thread(store.unknown, scope, admission)
                    except Exception:  # noqa: BLE001 -- a retained pending reservation still fails closed.
                        logger.error("mutation_outcome_unconfirmed")
                    observe("UNKNOWN")
                    return problem(
                        503,
                        "MUTATION_OUTCOME_UNKNOWN",
                        operation_id=admission.operation_id,
                    )

        return handle


class MutationFence:
    """An included router cannot bypass admission by retaining the default route class."""

    def __init__(self, app: ASGIApp, router: Any) -> None:
        self.app, self.router = app, router

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope.get("method", "GET").upper() in {
            "POST",
            "PUT",
            "PATCH",
            "DELETE",
        }:
            for context in iter_route_contexts(self.router.routes):
                match, _ = context.matches(scope)
                route = context.original_route
                if match == Match.FULL:
                    if (
                        not isinstance(route, IdempotentRoute)
                        or route.mutation_policy is None
                    ):
                        observe("REJECTED")
                        await problem(503, "MUTATION_POLICY_REQUIRED")(
                            scope, receive, send
                        )
                        return
                    break
        await self.app(scope, receive, send)
