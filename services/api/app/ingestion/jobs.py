"""Typed metadata-only admission/status contracts and tenant-scoped job storage."""

import hashlib
import json
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Literal
from uuid import UUID, uuid5

import structlog
from opentelemetry import trace
from pydantic import BaseModel, ConfigDict, Field

from app.database import begin_transaction

tracer = trace.get_tracer("verimed.ingestion.jobs")
Stage = Literal[
    "PLANNING", "DIALOGUE", "AUDIO", "SCRIBE", "NORMALIZING", "READY", "FAILED"
]
Role = Literal["verimed_api", "verimed_ingestion", "verimed_simulator_api"]


class GenerateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    patient_id: str = Field(pattern=r"^[A-Za-z0-9.-]{1,64}$")
    mode: Literal["organic"] = "organic"


class RunStatus(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: UUID
    stage: Stage
    mode: Literal["organic", "injected"]
    created_at: datetime
    updated_at: datetime
    failure_reason: (
        Literal[
            "GENERATION_FAILED",
            "SCRIBE_FAILED",
            "NORMALIZATION_FAILED",
            "WORKFLOW_FAILED",
            "WORKFLOW_EXPIRED",
        ]
        | None
    )
    usage: dict[str, Any]


class JobUnavailable(RuntimeError):
    pass


class JobStore:
    def __init__(
        self, client: Any, connection: dict[str, str], tenant_id: UUID, role: Role
    ) -> None:
        self.client, self.connection, self.tenant_id, self.role = (
            client,
            dict(connection),
            tenant_id,
            role,
        )

    def execute(self, tx: str, sql: str, **values: Any) -> list[dict[str, Any]]:
        parameters = []
        for name, value in values.items():
            field: dict[str, Any]
            if value is None:
                field = {"isNull": True}
            elif isinstance(value, bool):
                field = {"booleanValue": value}
            elif isinstance(value, int):
                field = {"longValue": value}
            else:
                field = {"stringValue": str(value)}
            parameters.append({"name": name, "value": field})
        response = self.client.execute_statement(
            **self.connection,
            transactionId=tx,
            sql=sql,
            parameters=parameters,
            formatRecordsAs="JSON",
        )
        return list(json.loads(response.get("formattedRecords", "[]")))

    @contextmanager
    def transaction(self) -> Iterator[str]:
        finish = {name: self.connection[name] for name in ("resourceArn", "secretArn")}
        tx = begin_transaction(self.client, self.connection)
        try:
            roles = {
                "verimed_api": "SET LOCAL ROLE verimed_api",
                "verimed_ingestion": "SET LOCAL ROLE verimed_ingestion",
                "verimed_simulator_api": "SET LOCAL ROLE verimed_simulator_api",
            }
            self.execute(tx, roles[self.role])
            self.execute(tx, "SET LOCAL statement_timeout = '20s'")
            self.execute(tx, "SET LOCAL lock_timeout = '3s'")
            self.execute(
                tx,
                "SELECT set_config('app.tenant_id', :tenant, true)",
                tenant=self.tenant_id,
            )
            yield tx
            self.client.commit_transaction(**finish, transactionId=tx)
        except Exception:
            try:
                self.client.rollback_transaction(**finish, transactionId=tx)
            except Exception:  # noqa: BLE001 -- no SQL or clinical payloads in errors
                structlog.get_logger().error(
                    "ingestion_transaction_rollback_unavailable"
                )
            raise

    def admit(self, run_id: UUID, actor: UUID, request: GenerateRequest) -> None:
        with self.transaction() as tx:
            self.execute(
                tx,
                "SELECT pg_advisory_xact_lock(hashtextextended(:tenant,0))",
                tenant=self.tenant_id,
            )
            existing = self.execute(
                tx,
                "SELECT actor_id::text,fhir_patient_id FROM ingestion_runs WHERE id=CAST(:run AS uuid)",
                run=run_id,
            )
            if existing:
                if existing[0] != {
                    "actor_id": str(actor),
                    "fhir_patient_id": request.patient_id,
                }:
                    raise JobUnavailable("ADMISSION_IDENTITY_MISMATCH")
                return
            budget = self.execute(
                tx,
                "SELECT count(*) FILTER (WHERE created_at > now()-interval '1 day') AS daily, count(*) FILTER (WHERE stage NOT IN ('READY','FAILED')) AS active FROM ingestion_runs",
            )
            if int(budget[0]["daily"]) >= 20 or int(budget[0]["active"]) >= 2:
                raise JobUnavailable("GENERATION_CAPACITY_LIMIT")
            self.execute(
                tx,
                "INSERT INTO ingestion_runs(tenant_id,id,actor_id,fhir_patient_id,mode) VALUES(CAST(:tenant AS uuid),CAST(:run AS uuid),CAST(:actor AS uuid),:patient,:mode)",
                tenant=self.tenant_id,
                run=run_id,
                actor=actor,
                patient=request.patient_id,
                mode=request.mode,
            )

    def get_private(self, run_id: UUID) -> dict[str, Any] | None:
        with self.transaction() as tx:
            rows = self.execute(
                tx,
                "SELECT id::text,fhir_patient_id,stage,source_info,usage,mode FROM ingestion_runs WHERE id=CAST(:run AS uuid)",
                run=run_id,
            )
        return rows[0] if rows else None

    def status(self, run_id: UUID) -> RunStatus | None:
        with self.transaction() as tx:
            rows = self.execute(
                tx,
                "SELECT id::text,stage,mode,created_at::text,updated_at::text,failure_reason,usage FROM ingestion_runs WHERE id=CAST(:run AS uuid)",
                run=run_id,
            )
        if not rows:
            return None
        value = rows[0]
        value["created_at"] = datetime.fromisoformat(value["created_at"])
        value["updated_at"] = datetime.fromisoformat(value["updated_at"])
        return RunStatus.model_validate(value)

    def update(
        self,
        run_id: UUID,
        stage: Stage,
        *,
        source: dict[str, Any] | None = None,
        usage: dict[str, Any] | None = None,
        failure: str | None = None,
    ) -> None:
        with self.transaction() as tx:
            rows = self.execute(
                tx,
                "UPDATE ingestion_runs SET stage=:stage, source_info=source_info || CAST(:source AS jsonb), usage=usage || CAST(:usage AS jsonb), failure_reason=:failure,updated_at=clock_timestamp() WHERE id=CAST(:run AS uuid) AND stage NOT IN ('READY','FAILED') RETURNING id::text",
                run=run_id,
                stage=stage,
                source=json.dumps(source or {}),
                usage=json.dumps(usage or {}),
                failure=failure,
            )
            if not rows:
                raise JobUnavailable("RUN_NOT_MUTABLE")
            if stage == "FAILED":
                self.execute(
                    tx,
                    "UPDATE encounters SET status='FAILED' WHERE id=CAST(:run AS uuid) AND status='INGESTING'",
                    run=run_id,
                )

    def materialize(self, run_id: UUID, sex: str) -> None:
        with self.transaction() as tx:
            runs = self.execute(
                tx,
                "SELECT fhir_patient_id FROM ingestion_runs WHERE id=CAST(:run AS uuid) AND stage NOT IN ('READY','FAILED') FOR UPDATE",
                run=run_id,
            )
            if len(runs) != 1:
                raise JobUnavailable("RUN_NOT_MUTABLE")
            fhir = runs[0]["fhir_patient_id"]
            self.execute(
                tx,
                "INSERT INTO patients(tenant_id,id,fhir_patient_id,display_token,sex,source) VALUES(CAST(:tenant AS uuid),CAST(:id AS uuid),:fhir,:token,:sex,'FHIR') ON CONFLICT(tenant_id,fhir_patient_id) DO NOTHING",
                tenant=self.tenant_id,
                id=uuid5(self.tenant_id, "patient:" + fhir),
                fhir=fhir,
                token=patient_token(self.tenant_id, fhir),
                sex=sex,
            )
            self.execute(
                tx,
                "INSERT INTO encounters(tenant_id,id,patient_id,scribe_adapter,status,started_at,source) SELECT r.tenant_id,r.id,p.id,'healthscribe','INGESTING',r.created_at,'simulator' FROM ingestion_runs r JOIN patients p ON p.tenant_id=r.tenant_id AND p.fhir_patient_id=r.fhir_patient_id WHERE r.id=CAST(:run AS uuid) ON CONFLICT(tenant_id,id) DO NOTHING",
                run=run_id,
            )

    def expire(self) -> None:
        with self.transaction() as tx:
            self.execute(
                tx,
                "WITH expired AS (UPDATE ingestion_runs SET stage='FAILED',failure_reason='WORKFLOW_EXPIRED',updated_at=clock_timestamp() WHERE stage NOT IN ('READY','FAILED') AND created_at<clock_timestamp()-interval '45 minutes' RETURNING id) UPDATE encounters SET status='FAILED' WHERE id IN (SELECT id FROM expired)",
            )

    def bind_execution(self, run_id: UUID, arn: str) -> None:
        with self.transaction() as tx:
            self.execute(
                tx,
                "UPDATE ingestion_runs SET execution_arn=:arn WHERE id=CAST(:run AS uuid) AND (execution_arn IS NULL OR execution_arn=:arn)",
                run=run_id,
                arn=arn,
            )


def patient_token(tenant_id: UUID, fhir_id: str) -> str:
    return (
        "PT-"
        + hashlib.sha256(f"{tenant_id}:{fhir_id}".encode()).hexdigest()[:10].upper()
    )
