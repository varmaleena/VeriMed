"""Real dev Aurora admission, replay and isolation; operational metadata only."""

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import boto3  # type: ignore[import-untyped]
from app.database import begin_transaction
from app.idempotency import (
    Admission,
    DataApiMutationStore,
    MutationReceipt,
    MutationScope,
    StoreUnavailable,
)
from app.idempotency_sql import READ
from app.migrations import apply
from botocore.config import Config  # type: ignore[import-untyped]
from botocore.exceptions import ClientError  # type: ignore[import-untyped]


def verify() -> dict[str, object]:
    session = boto3.Session(profile_name="default", region_name="us-east-1")
    if session.client("sts").get_caller_identity()["Account"] != "160885292760":
        raise ValueError("Only the authorized dev account may be verified")
    stack = session.client("cloudformation").describe_stacks(StackName="CellWorklist")[
        "Stacks"
    ][0]
    tags = {item["Key"]: item["Value"] for item in stack["Tags"]}
    if stack["StackStatus"] not in {"CREATE_COMPLETE", "UPDATE_COMPLETE"} or any(
        tags.get(k) != v
        for k, v in {"Project": "verimed", "Env": "dev", "Tenant": "a"}.items()
    ):
        raise ValueError("Only the authorized dev cell may be verified")
    outputs = {item["OutputKey"]: item["OutputValue"] for item in stack["Outputs"]}
    client = session.client(
        "rds-data",
        config=Config(
            connect_timeout=5,
            read_timeout=60,
            retries={"max_attempts": 0},
            max_pool_connections=16,
        ),
    )
    connection = {
        "resourceArn": outputs["ClusterArn"],
        "secretArn": outputs["SecretArn"],
        "database": "verimed",
    }
    print(
        "Estimated additional Aurora validation spend: below $0.10; no clinical records created.",
        flush=True,
    )
    revisions = apply(client, connection)
    backend = DataApiMutationStore(client, connection)
    tenant, other = uuid4(), uuid4()
    actor, key = (
        hashlib.sha256(uuid4().bytes).hexdigest(),
        hashlib.sha256(uuid4().bytes).hexdigest(),
    )
    scope = MutationScope(tenant, actor, "platform.verify", key)
    actor_scope = MutationScope(
        tenant, hashlib.sha256(uuid4().bytes).hexdigest(), "platform.verify", key
    )
    tenant_scope = MutationScope(other, actor, "platform.verify", key)
    unknown_scope = MutationScope(
        tenant, actor, "platform.verify", hashlib.sha256(uuid4().bytes).hexdigest()
    )
    scopes = [scope, actor_scope, tenant_scope, unknown_scope]
    checks: list[str] = []
    try:
        print("Verifying concurrent metadata reservations.", flush=True)
        with ThreadPoolExecutor(max_workers=8) as pool:
            admissions = list(
                pool.map(lambda _: backend.acquire(scope, "a" * 64), range(16))
            )
        owners = [item for item in admissions if item.state == "ACQUIRED"]
        print(
            json.dumps({"admissions": len(admissions), "owners": len(owners)}),
            flush=True,
        )
        if len(owners) != 1 or any(
            item.state not in {"ACQUIRED", "PENDING"} for item in admissions
        ):
            raise RuntimeError("Concurrent admission was not unique")
        owner = owners[0]
        print("Verifying receipt completion and replay.", flush=True)
        checks.append("sixteen_concurrent_attempts_one_handler_admission")
        receipt = MutationReceipt(
            operation_id=owner.operation_id, resource_id=uuid4(), state="ACCEPTED"
        )
        try:
            backend.complete(
                scope,
                Admission("ACQUIRED", owner.operation_id, owner=uuid4()),
                receipt,
                202,
            )
        except StoreUnavailable:
            checks.append("foreign_owner_completion_denied")
        else:
            raise RuntimeError("Foreign ownership was accepted")
        backend.complete(scope, owner, receipt, 202)
        backend.unknown(scope, owner)
        replay = backend.acquire(scope, "a" * 64)
        if (
            replay.state != "REPLAY"
            or replay.receipt != receipt
            or replay.http_status != 202
        ):
            raise RuntimeError("Stored receipt did not replay")
        checks.append("completed_receipt_replays_and_cannot_be_downgraded")
        if backend.acquire(scope, "b" * 64).state != "CONFLICT":
            raise RuntimeError("Changed input reused a key")
        checks.append("changed_request_conflicts")
        for name, foreign in [("actor", actor_scope), ("tenant", tenant_scope)]:
            print("Verifying scoped receipt isolation.", flush=True)
            with backend.transaction(scope) as tx:
                if backend.execute(tx, READ, **backend.keys(foreign)):
                    raise RuntimeError("Cross-scope receipt visibility")
            own = backend.acquire(foreign, "a" * 64)
            if own.state != "ACQUIRED" or own.operation_id == owner.operation_id:
                raise RuntimeError("Independent scope shared a receipt")
            checks.append(name + "_rls_and_key_namespace_isolation")
        pending = backend.acquire(unknown_scope, "a" * 64)
        print("Verifying unknown outcome and runtime reader denial.", flush=True)
        backend.unknown(unknown_scope, pending)
        if backend.acquire(unknown_scope, "a" * 64).state != "UNKNOWN":
            raise RuntimeError("Unknown operation was re-admitted")
        checks.append("unknown_outcome_never_re_admitted")
        try:
            client.execute_statement(
                **{**connection, "secretArn": outputs["RuntimeSecretArn"]},
                sql="SELECT count(*) FROM public.mutation_requests",
            )
        except ClientError as error:
            if (
                error.response.get("Error", {}).get("Code") != "DatabaseErrorException"
                or "permission denied"
                not in error.response.get("Error", {}).get("Message", "").lower()
            ):
                raise RuntimeError(
                    "Database-level reader denial was not confirmed"
                ) from None
            checks.append("existing_runtime_reader_denied_receipt_access")
        else:
            raise RuntimeError("Read-only runtime accessed mutation receipts")
        return {
            "status": "PASS",
            "verified_at": datetime.now(UTC).isoformat(),
            "applied_revisions": revisions,
            "real_aurora_data_api": True,
            "concurrent_attempts": 16,
            "successful_admissions": 1,
            "checks": checks,
            "clinical_records_created": False,
            "diagnostic_rows_remaining": 0,
            "estimated_validation_cost_usd_upper_bound": 0.10,
        }
    finally:
        try:
            # Table owner has DELETE but still obeys FORCE RLS. Set each exact probe scope;
            # never disable policies or grant DELETE to the command runtime role.
            for item in scopes:
                tx = begin_transaction(client, connection)
                finish = {
                    "resourceArn": connection["resourceArn"],
                    "secretArn": connection["secretArn"],
                    "transactionId": tx,
                }
                try:
                    backend.execute(
                        tx,
                        "SELECT set_config('app.tenant_id',:tenant,true) AS tenant_context,set_config('app.actor_hash',:actor,true) AS actor_context",
                        tenant=str(item.tenant_id),
                        actor=item.actor_hash,
                    )
                    backend.execute(
                        tx,
                        "DELETE FROM public.mutation_requests WHERE tenant_id=CAST(:tenant AS uuid) AND actor_hash=:actor AND operation=:operation AND key_hash=:key",
                        **backend.keys(item),
                    )
                    if backend.execute(tx, READ, **backend.keys(item)):
                        raise RuntimeError("Diagnostic metadata cleanup failed")
                    client.commit_transaction(**finish)
                except Exception:
                    client.rollback_transaction(**finish)
                    raise
        finally:
            client.close()


if __name__ == "__main__":
    try:
        report = verify()
    except Exception:  # noqa: BLE001 -- never print provider messages, SQL parameters or secrets.
        report = {"status": "FAIL", "reason": "AURORA_IDEMPOTENCY_CHECK_FAILED"}
    Path("docs/idempotency-aurora-verification.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(report))
    raise SystemExit(0 if report["status"] == "PASS" else 1)
