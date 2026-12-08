"""Real PostgreSQL concurrency, ownership and RLS checks with non-clinical metadata."""

import asyncio
import hashlib
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from app.idempotency_sql import COMPLETE, READ, RESERVE, UNKNOWN
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine


async def verify() -> dict[str, Any]:
    engine = create_async_engine(
        os.environ["DATABASE_URL"], echo=False, pool_size=12, max_overflow=4
    )
    tenant, other = uuid4(), uuid4()
    actor, key = (
        hashlib.sha256(uuid4().bytes).hexdigest(),
        hashlib.sha256(uuid4().bytes).hexdigest(),
    )
    common: dict[str, Any] = {
        "tenant": tenant,
        "actor": actor,
        "operation": "platform.verify",
        "key": key,
        "request": "a" * 64,
    }

    async def context(
        connection: AsyncConnection,
        *,
        selected_tenant: str | None = None,
        selected_actor: str | None = None,
        role: str = "verimed_mutation",
    ) -> None:
        if role not in {"verimed_mutation", "verimed_api"}:
            raise ValueError("Invalid verification role")
        if role == "verimed_mutation":
            await connection.execute(text("SET LOCAL ROLE verimed_mutation"))
        else:
            await connection.execute(text("SET LOCAL ROLE verimed_api"))
        await connection.execute(
            text(
                "SELECT set_config('app.tenant_id',:tenant,true) AS tenant_context,set_config('app.actor_hash',:actor,true) AS actor_context"
            ),
            {
                "tenant": selected_tenant or str(tenant),
                "actor": selected_actor or actor,
            },
        )

    async def claim(_: int) -> dict[str, Any] | None:
        values = {
            **common,
            "id": uuid4(),
            "owner": hashlib.sha256(uuid4().bytes).hexdigest(),
        }
        async with engine.begin() as connection:
            await context(connection)
            rows = (await connection.execute(text(RESERVE), values)).mappings().all()
            return values if rows else None

    checks: list[str] = []
    try:
        owners = [
            owner
            for owner in await asyncio.gather(*(claim(i) for i in range(16)))
            if owner is not None
        ]
        if len(owners) != 1:
            raise RuntimeError("Concurrent admission was not unique")
        owner = owners[0]
        checks.append("sixteen_concurrent_attempts_one_reservation")
        async with engine.begin() as connection:
            await context(connection)
            values = {
                **owner,
                "resource": uuid4(),
                "outcome": "ACCEPTED",
                "status": 202,
            }
            wrong = await connection.execute(
                text(COMPLETE), {**values, "owner": "f" * 64}
            )
            if wrong.mappings().all():
                raise RuntimeError("Foreign owner completed a reservation")
            completed = await connection.execute(text(COMPLETE), values)
            if len(completed.mappings().all()) != 1:
                raise RuntimeError("Owned completion failed")
            await connection.execute(text(UNKNOWN), owner)
            row = (await connection.execute(text(READ), common)).mappings().one()
            if row["state"] != "COMPLETED" or row["http_status"] != 202:
                raise RuntimeError("Completion was not preserved")
            checks.extend(["owner_token_required", "completed_receipt_not_downgraded"])
            try:
                async with connection.begin_nested():
                    await connection.execute(
                        text(
                            "UPDATE public.mutation_requests SET request_hash=:request"
                        ),
                        {"request": "b" * 64},
                    )
            except DBAPIError:
                checks.append("fingerprint_update_denied")
            else:
                raise RuntimeError("Request fingerprint was mutable")
        for name, values in [
            ("tenant", {"selected_tenant": str(other)}),
            ("actor", {"selected_actor": "e" * 64}),
        ]:
            async with engine.begin() as connection:
                await context(connection, **values)
                if (await connection.execute(text(READ), common)).mappings().all():
                    raise RuntimeError("Receipt isolation failed")
                try:
                    async with connection.begin_nested():
                        await connection.execute(
                            text(RESERVE),
                            {
                                **owner,
                                "key": hashlib.sha256(uuid4().bytes).hexdigest(),
                                "id": uuid4(),
                            },
                        )
                except DBAPIError:
                    checks.append(name + "_rls_read_and_write_denied")
                else:
                    raise RuntimeError("Cross-scope insertion was accepted")
        async with engine.begin() as connection:
            await context(connection, role="verimed_api")
            try:
                async with connection.begin_nested():
                    await connection.execute(text(READ), common)
            except DBAPIError:
                checks.append("clinical_reader_cannot_access_receipts")
            else:
                raise RuntimeError("Reader could access command receipts")
        return {
            "status": "PASS",
            "verified_at": datetime.now(UTC).isoformat(),
            "real_postgresql": True,
            "concurrent_attempts": 16,
            "successful_reservations": 1,
            "checks": checks,
            "clinical_records_created": False,
        }
    finally:
        try:
            async with engine.begin() as connection:
                await connection.execute(
                    text(
                        "DELETE FROM public.mutation_requests WHERE tenant_id IN (:tenant,:other)"
                    ),
                    {"tenant": tenant, "other": other},
                )
                remaining = await connection.scalar(
                    text(
                        "SELECT count(*) FROM public.mutation_requests WHERE tenant_id IN (:tenant,:other)"
                    ),
                    {"tenant": tenant, "other": other},
                )
                if remaining != 0:
                    raise RuntimeError("Diagnostic metadata cleanup failed")
        finally:
            await engine.dispose()


if __name__ == "__main__":
    try:
        result = asyncio.run(verify())
    except Exception:  # noqa: BLE001 -- connection/driver errors can include credentials or statement parameters.
        result = {"status": "FAIL", "reason": "POSTGRES_IDEMPOTENCY_CHECK_FAILED"}
    Path("docs/idempotency-postgres-verification.json").write_text(
        json.dumps(result, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(result))
    raise SystemExit(0 if result["status"] == "PASS" else 1)
