"""HTTP/store doubles live only in unit tests; deployed checks use real Aurora."""

import hashlib
import threading
from typing import Any
from uuid import UUID, uuid4

import pytest
from app.idempotency import Admission, MutationReceipt, MutationScope, fingerprint
from app.mutation_route import IdempotentRoute, MutationFence, MutationIdentity
from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.testclient import TestClient
from starlette.responses import JSONResponse

TENANT = uuid4()


class Store:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.rows: dict[MutationScope, tuple[str, Admission]] = {}
        self.unavailable = False
        self.complete_fails = False

    def acquire(self, scope: MutationScope, request_hash: str) -> Admission:
        if self.unavailable:
            raise RuntimeError("unit-private-marker")
        with self.lock:
            prior = self.rows.get(scope)
            if prior:
                digest, admission = prior
                return (
                    Admission("CONFLICT", admission.operation_id)
                    if digest != request_hash
                    else admission
                )
            owner = Admission("ACQUIRED", uuid4(), owner=uuid4())
            self.rows[scope] = (request_hash, Admission("PENDING", owner.operation_id))
            return owner

    def complete(
        self,
        scope: MutationScope,
        admission: Admission,
        receipt: MutationReceipt,
        status: int,
    ) -> None:
        if self.complete_fails:
            raise RuntimeError("unit-private-marker")
        with self.lock:
            self.rows[scope] = (
                self.rows[scope][0],
                Admission(
                    "REPLAY",
                    admission.operation_id,
                    receipt=receipt,
                    http_status=status,
                ),
            )

    def unknown(self, scope: MutationScope, admission: Admission) -> None:
        with self.lock:
            if self.rows[scope][1].state == "PENDING":
                self.rows[scope] = (
                    self.rows[scope][0],
                    Admission("UNKNOWN", admission.operation_id),
                )


def fixture_app() -> tuple[FastAPI, Store, list[UUID]]:
    app = FastAPI()
    app.router.route_class = IdempotentRoute
    store = Store()
    app.state.mutation_store = store
    effects: list[UUID] = []

    async def authorize(request: Request, action: str) -> MutationIdentity:
        if request.headers.get("authorization") != "Bearer unit-authorized":
            raise HTTPException(401)
        if request.headers.get("x-denied"):
            raise HTTPException(403)
        assert action == "ImportEncounter"
        return MutationIdentity(
            UUID(request.headers.get("x-tenant", str(TENANT))),
            request.headers.get("x-actor", "unit-actor"),
        )

    app.state.mutation_authorize = authorize
    router = APIRouter(route_class=IdempotentRoute)

    @router.post(
        "/commands/{target}",
        status_code=202,
        openapi_extra={
            "x-verimed-idempotency": {
                "operation": "encounter.import",
                "action": "ImportEncounter",
            }
        },
    )
    async def command(request: Request, target: str, body: dict[str, Any]) -> Any:
        operation = request.state.mutation_operation_id
        effects.append(operation)
        if body.get("fail"):
            raise RuntimeError("unit-private-marker")
        if body.get("leak"):
            return JSONResponse({"patient_name": "unit-private-marker"})
        return MutationReceipt(
            operation_id=operation, resource_id=uuid4(), state="ACCEPTED"
        )

    app.include_router(router)
    app.add_middleware(MutationFence, router=app.router)
    return app, store, effects


def headers(key: str | None = None) -> dict[str, str]:
    return {
        "Authorization": "Bearer unit-authorized",
        "Idempotency-Key": key or str(uuid4()),
    }


def test_retries_replay_only_one_effect_and_changed_request_conflicts() -> None:
    app, _, effects = fixture_app()
    with TestClient(app) as client:
        auth = headers()
        first = client.post(
            "/commands/a", json={"input": "unit-private-marker"}, headers=auth
        )
        replay = client.post(
            "/commands/a", json={"input": "unit-private-marker"}, headers=auth
        )
        conflict = client.post("/commands/a", json={"input": "changed"}, headers=auth)
        path_conflict = client.post(
            "/commands/b", json={"input": "unit-private-marker"}, headers=auth
        )
        assert first.status_code == replay.status_code == 202
        assert first.content == replay.content and len(effects) == 1
        assert replay.headers["Idempotency-Replayed"] == "true"
        assert conflict.status_code == path_conflict.status_code == 409
        assert "unit-private-marker" not in replay.text
        assert set(replay.json()) == {"operation_id", "resource_id", "state"}


def test_authorization_is_required_again_before_replay_and_isolation_is_by_tenant_and_actor() -> (
    None
):
    app, store, effects = fixture_app()
    with TestClient(app) as client:
        auth = headers()
        first = client.post("/commands/a", json={}, headers=auth)
        assert first.status_code == 202
        assert (
            client.post(
                "/commands/a", json={}, headers={**auth, "x-denied": "1"}
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/commands/a",
                json={},
                headers={"Idempotency-Key": auth["Idempotency-Key"]},
            ).status_code
            == 401
        )
        for extra in ({"x-actor": "unit-other-actor"}, {"x-tenant": str(uuid4())}):
            response = client.post("/commands/a", json={}, headers={**auth, **extra})
            assert (
                response.status_code == 202
                and response.json()["operation_id"] != first.json()["operation_id"]
            )
    assert len(effects) == len(store.rows) == 3


@pytest.mark.parametrize("failure", ["handler", "completion", "receipt"])
def test_uncertain_outcomes_never_repeat_or_expose_payloads(
    failure: str, capsys: pytest.CaptureFixture[str]
) -> None:
    app, store, effects = fixture_app()
    store.complete_fails = failure == "completion"
    body = {"fail": failure == "handler", "leak": failure == "receipt"}
    with TestClient(app) as client:
        auth = headers()
        first = client.post("/commands/a", json=body, headers=auth)
        second = client.post("/commands/a", json=body, headers=auth)
        assert first.status_code == second.status_code == 503 and len(effects) == 1
        assert "unit-private-marker" not in first.text + second.text
    assert "unit-private-marker" not in capsys.readouterr().out


def test_unavailable_admission_runs_no_effect() -> None:
    app, store, effects = fixture_app()
    store.unavailable = True
    with TestClient(app) as client:
        assert client.post("/commands/a", json={}, headers=headers()).status_code == 503
    assert effects == []


@pytest.mark.parametrize(
    "key", ["", "unit-private-marker", str(UUID(int=1)), "0" * 100]
)
def test_invalid_keys_do_not_reach_store_or_effects(key: str) -> None:
    app, store, effects = fixture_app()
    with TestClient(app) as client:
        response = client.post(
            "/commands/a", json={}, headers={**headers(), "Idempotency-Key": key}
        )
        assert response.status_code == 400
    assert not store.rows and not effects


def test_request_bound_and_openapi_header_contract() -> None:
    app, store, effects = fixture_app()
    with TestClient(app) as client:
        response = client.post(
            "/commands/a", content=b"x" * 1_048_577, headers=headers()
        )
        assert response.status_code == 413 and not store.rows and not effects
        schema = client.get("/openapi.json").json()
        parameters = schema["paths"]["/commands/{target}"]["post"]["parameters"]
        assert (
            sum(p["name"] == "Idempotency-Key" and p["required"] for p in parameters)
            == 1
        )


@pytest.mark.parametrize("method", ["POST", "post"])
def test_mutating_route_without_explicit_policy_cannot_be_registered(
    method: str,
) -> None:
    app = FastAPI()
    app.router.route_class = IdempotentRoute
    with pytest.raises(ValueError):
        app.api_route("/unsafe", methods=[method])(dict)


def test_included_router_cannot_bypass_the_mutation_fence() -> None:
    app = FastAPI()
    router = APIRouter()
    effects: list[str] = []

    @router.post("/unsafe")
    def unsafe() -> dict[str, str]:
        effects.append("unexpected")
        return {"state": "unexpected"}

    app.include_router(router)
    app.add_middleware(MutationFence, router=app.router)
    with TestClient(app) as client:
        assert client.post("/unsafe").status_code == 503
    assert effects == []


def test_pending_admission_never_invokes_handler() -> None:
    app, store, effects = fixture_app()
    key = uuid4()
    scope = MutationScope(
        TENANT,
        hashlib.sha256(b"unit-actor").hexdigest(),
        "encounter.import",
        hashlib.sha256(key.bytes).hexdigest(),
    )
    store.acquire(scope, fingerprint("POST", "/commands/a", b"", b"{}"))
    with TestClient(app) as client:
        response = client.post(
            "/commands/a",
            content=b"{}",
            headers={**headers(str(key)), "Content-Type": "application/json"},
        )
        assert response.status_code == 409 and response.headers["Retry-After"] == "5"
    assert effects == []
