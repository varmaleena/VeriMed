"""Deterministic workflow admission with a durable database outbox."""

import json
from typing import Any
from uuid import UUID

from botocore.exceptions import ClientError  # type: ignore[import-untyped]

from .jobs import JobStore


def start_workflow(store: JobStore, client: Any, machine_arn: str, run_id: UUID) -> str:
    name = "ingest-" + run_id.hex
    payload = json.dumps(
        {"tenant_id": str(store.tenant_id), "run_id": str(run_id)},
        sort_keys=True,
        separators=(",", ":"),
    )
    try:
        response = client.start_execution(
            stateMachineArn=machine_arn, name=name, input=payload
        )
        arn = str(response["executionArn"])
    except ClientError as error:
        if error.response["Error"]["Code"] != "ExecutionAlreadyExists":
            raise
        arn = machine_arn.replace(":stateMachine:", ":execution:") + ":" + name
        execution = client.describe_execution(executionArn=arn)
        if (
            execution.get("input") != payload
            or execution.get("stateMachineArn") != machine_arn
        ):
            raise ValueError("WORKFLOW_IDENTITY_MISMATCH") from None
    store.bind_execution(run_id, arn)
    return arn


def drain_outbox(store: JobStore, client: Any, machine_arn: str) -> int:
    with store.transaction() as tx:
        rows = store.execute(
            tx,
            "SELECT id::text FROM ingestion_runs WHERE execution_arn IS NULL AND stage NOT IN ('READY','FAILED') ORDER BY created_at LIMIT 20",
        )
    count = 0
    for row in rows:
        start_workflow(store, client, machine_arn, UUID(row["id"]))
        count += 1
    return count
