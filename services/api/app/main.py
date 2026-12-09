"""Read-only Worklist API, reached through API Gateway's Cognito authorizer."""

import asyncio
import json
import os
from datetime import UTC, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

import boto3  # type: ignore[import-untyped]
import structlog
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from mangum import Mangum
from opentelemetry import trace
from pydantic import AwareDatetime, BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.database import begin_transaction
from app.error_reporting import configure as configure_error_reporting
from app.error_reporting import flush as flush_error_reporting
from app.error_reporting import report
from app.fhir import PatientPage, read_patients
from app.mutation_route import IdempotentRoute, MutationFence, MutationIdentity
from app.telemetry import TraceMiddleware, configure, log_trace_ids

provider = configure()
tracer = trace.get_tracer("verimed.api")
structlog.configure(processors=[log_trace_ids, structlog.processors.JSONRenderer()])
logger = structlog.get_logger()
configure_error_reporting()
begin_read_transaction = begin_transaction
app = FastAPI(title="ChartVigil cell API", version="0.1.0", root_path="/v1")
app.router.route_class = IdempotentRoute
app.state.mutation_store = (
    None  # Bind a separately scoped writer when Phase 2 adds commands.
)
app.add_middleware(MutationFence, router=app.router)
app.add_middleware(TraceMiddleware)
bearer = HTTPBearer(auto_error=False)
Status = Literal[
    "INGESTING", "READY_FOR_AUDIT", "AUDITING", "IN_REVIEW", "SIGNED", "FAILED"
]


class Principal(BaseModel):
    sub: str
    tenant_id: UUID
    roles: list[str]


class Encounter(BaseModel):
    id: UUID
    patient_token: str
    birth_year: int | None
    sex: str | None
    started_at: AwareDatetime
    status: Status
    scribe_adapter: str
    assigned_user_id: UUID | None


class EncounterPage(BaseModel):
    items: list[Encounter]
    has_more: bool


def aws_client(service: str) -> Any:
    return boto3.client(service)


def principal(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> Principal:
    event = request.scope.get("aws.event", {})
    claims = (
        event.get("requestContext", {})
        .get("authorizer", {})
        .get("jwt", {})
        .get("claims", {})
    )
    if (
        credentials is None
        or not claims.get("sub")
        or claims.get("token_use") != "access"
    ):
        raise HTTPException(401, "A valid Cognito access token is required")
    if claims.get("client_id") != os.environ["COGNITO_CLIENT_ID"]:
        raise HTTPException(401, "The token was issued for a different client")
    roles = claims.get("cognito:groups", [])
    if isinstance(roles, str):
        # HTTP API exposes array claims as JSON strings or bracketed values.
        try:
            roles = json.loads(roles)
        except json.JSONDecodeError:
            roles = roles.strip("[]").split(",")
    if not isinstance(roles, list) or not all(isinstance(role, str) for role in roles):
        raise HTTPException(403, "No valid clinical role is assigned")
    return Principal(
        sub=claims["sub"], tenant_id=UUID(os.environ["TENANT_ID"]), roles=roles
    )


def authorize(user: Principal, action: str = "ListEncounters") -> None:
    tenant = str(user.tenant_id)
    with tracer.start_as_current_span(
        "authorization.list_patients"
        if action == "ListPatients"
        else "authorization.list_encounters"
        if action == "ListEncounters"
        else "authorization.mutation",
        record_exception=False,
        set_status_on_exception=False,
    ):
        result = aws_client("verifiedpermissions").is_authorized(
            policyStoreId=os.environ["POLICY_STORE_ID"],
            principal={"entityType": "VeriMed::User", "entityId": user.sub},
            action={"actionType": "VeriMed::Action", "actionId": action},
            resource={"entityType": "VeriMed::Tenant", "entityId": tenant},
            entities={
                "entityList": [
                    {
                        "identifier": {
                            "entityType": "VeriMed::User",
                            "entityId": user.sub,
                        },
                        "attributes": {
                            "tenant": {"string": tenant},
                            "roles": {"set": [{"string": role} for role in user.roles]},
                        },
                        "parents": [],
                    },
                    {
                        "identifier": {
                            "entityType": "VeriMed::Tenant",
                            "entityId": tenant,
                        },
                        "attributes": {"tenant": {"string": tenant}},
                        "parents": [],
                    },
                ]
            },
        )
    if result["decision"] != "ALLOW" or result.get("errors"):
        raise HTTPException(403, "Clinical data access is not permitted")


async def authorize_mutation(request: Request, action: str) -> MutationIdentity:
    credentials = await bearer(request)
    user = principal(request, credentials)
    await asyncio.to_thread(authorize, user, action)
    return MutationIdentity(user.tenant_id, user.sub)


app.state.mutation_authorize = authorize_mutation


def list_encounters(
    user: Principal, status: Status | None, limit: int
) -> EncounterPage:
    client = aws_client("rds-data")
    connection = {
        "resourceArn": os.environ["DATABASE_CLUSTER_ARN"],
        "secretArn": os.environ["DATABASE_SECRET_ARN"],
        "database": "verimed",
    }
    with tracer.start_as_current_span(
        "database.encounters.list",
        record_exception=False,
        set_status_on_exception=False,
    ) as database_span:
        database_span.set_attribute("db.system.name", "postgresql")
        transaction = begin_read_transaction(client, connection)
        try:
            client.execute_statement(
                **connection,
                transactionId=transaction,
                sql="SET LOCAL ROLE verimed_api",
            )
            client.execute_statement(
                **connection,
                transactionId=transaction,
                sql="SELECT set_config('app.tenant_id', :tenant, true)",
                parameters=[
                    {"name": "tenant", "value": {"stringValue": str(user.tenant_id)}}
                ],
            )
            # RLS scopes both tables. Composite foreign keys enforce matching tenant ownership.
            statement = """
                SELECT e.id::text, p.display_token AS patient_token, p.birth_year, p.sex,
                       to_char(e.started_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS started_at,
                       e.status, e.scribe_adapter, e.assigned_user_id::text
                FROM encounters e JOIN patients p
                ON p.id = e.patient_id AND p.tenant_id = e.tenant_id
                WHERE (:status = '' OR e.status = :status)
                ORDER BY e.started_at DESC, e.id DESC LIMIT :page_size
            """
            result = client.execute_statement(
                **connection,
                transactionId=transaction,
                sql=statement,
                parameters=[
                    {"name": "status", "value": {"stringValue": status or ""}},
                    {"name": "page_size", "value": {"longValue": limit + 1}},
                ],
                formatRecordsAs="JSON",
            )
            items = [
                Encounter.model_validate(row)
                for row in json.loads(result["formattedRecords"])
            ]
            client.commit_transaction(
                resourceArn=connection["resourceArn"],
                secretArn=connection["secretArn"],
                transactionId=transaction,
            )
        except Exception:
            client.rollback_transaction(
                resourceArn=connection["resourceArn"],
                secretArn=connection["secretArn"],
                transactionId=transaction,
            )
            raise
    return EncounterPage(items=items[:limit], has_more=len(items) > limit)


@app.exception_handler(StarletteHTTPException)
def http_error(request: Request, error: StarletteHTTPException) -> JSONResponse:
    return JSONResponse(
        status_code=error.status_code,
        media_type="application/problem+json",
        content={
            "type": "about:blank",
            "title": str(error.detail),
            "status": error.status_code,
        },
    )


@app.exception_handler(Exception)
def unexpected_error(request: Request, error: Exception) -> JSONResponse:
    # Do not serialize exception text, request content, tokens or clinical records.
    logger.error("request_failed", error_code="API_UNAVAILABLE")
    report("API_UNAVAILABLE")
    return JSONResponse(
        status_code=503,
        media_type="application/problem+json",
        content={
            "type": "about:blank",
            "title": "Encounter service is temporarily unavailable",
            "status": 503,
        },
    )


@app.exception_handler(RequestValidationError)
def invalid_request(request: Request, error: RequestValidationError) -> JSONResponse:
    return JSONResponse(
        status_code=422,
        media_type="application/problem+json",
        content={
            "type": "about:blank",
            "title": "Invalid request parameters",
            "status": 422,
        },
    )


@app.get("/health", tags=["operations"])
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/encounters", response_model=EncounterPage, tags=["encounters"])
def encounters(
    user: Annotated[Principal, Depends(principal)],
    status: Status | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> EncounterPage:
    with tracer.start_as_current_span(
        "api.encounters.list", record_exception=False, set_status_on_exception=False
    ):
        authorize(user)
        result = list_encounters(user, status, limit)
        logger.info(
            "worklist_read",
            outcome="success",
            _aws={
                "Timestamp": int(datetime.now().timestamp() * 1000),
                "CloudWatchMetrics": [
                    {
                        "Namespace": "VeriMed",
                        "Dimensions": [[]],
                        "Metrics": [{"Name": "WorklistReads", "Unit": "Count"}],
                    }
                ],
            },
            WorklistReads=1,
        )
        return result


@app.get("/patients", response_model=PatientPage, tags=["patients"])
def patients(
    user: Annotated[Principal, Depends(principal)],
    cursor: Annotated[str | None, Query(max_length=8192)] = None,
) -> PatientPage:
    with tracer.start_as_current_span(
        "api.patients.list", record_exception=False, set_status_on_exception=False
    ):
        authorize(user, "ListPatients")
        expiry = datetime.fromisoformat(os.environ["FHIR_EXPIRES_AT"])
        if datetime.now(UTC) >= expiry:
            raise HTTPException(410, "The synthetic-data testing window has ended")
        result = read_patients(cursor)
        logger.info(
            "patients_read",
            outcome="success",
            _aws={
                "Timestamp": int(datetime.now().timestamp() * 1000),
                "CloudWatchMetrics": [
                    {
                        "Namespace": "VeriMed",
                        "Dimensions": [[]],
                        "Metrics": [{"Name": "PatientReads", "Unit": "Count"}],
                    }
                ],
            },
            PatientReads=1,
        )
        return result


_gateway = Mangum(app, api_gateway_base_path="/v1", lifespan="off")


def handler(event: dict[str, Any], context: Any) -> Any:
    try:
        # This exact non-HTTP event can only arrive through IAM-authorized Lambda
        # invocation. API Gateway always supplies an HTTP event envelope; no public
        # test route, request payload or user-selected message is accepted.
        if event == {"source": "verimed.telemetry.self-test"}:
            with tracer.start_as_current_span(
                "operations.telemetry.self_test",
                record_exception=False,
                set_status_on_exception=False,
            ):
                event_id = report("TELEMETRY_SELF_TEST")
                logger.info(
                    "telemetry_self_test",
                    outcome="EMITTED" if event_id else "UNAVAILABLE",
                )
                return {
                    "status": "EMITTED" if event_id else "UNAVAILABLE",
                    "event_id": event_id,
                }
        return _gateway(event, context)
    finally:
        flush_error_reporting()
        if os.environ.get("VERIMED_TRACE_EXPORTER") == "aws":
            provider.force_flush(timeout_millis=1500)
