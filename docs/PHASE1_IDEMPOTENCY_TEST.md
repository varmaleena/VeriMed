# Phase 1 durable mutation admission

Every future POST/PUT/PATCH/DELETE route must declare an operation and authorization
action through `x-verimed-idempotency`. The API's outer mutation fence rejects included
routers that bypass this contract. Authorization runs again before replay lookup.
Requests require a UUIDv4 `Idempotency-Key`; the tenant, actor, operation, path, query
and exact request bytes bind its use. Reusing a key with different input conflicts.

The database confirms a unique reservation before admitting the handler. Only a
`MutationReceipt` containing UUIDs and an ACCEPTED/COMPLETED state can be replayed.
Pending or unknown attempts never regain ownership automatically, even when stale.
An uncertain reservation/completion commit produces an unavailable response. Clients
must retain their key and reconcile by operation_id, not generate a fresh key to bypass it.
This is at-most-once admission; later external workers still need outbox/reconciliation
and service-specific idempotency for side effects.

Migration 004 adds a forced tenant-and-actor RLS table and a separate NOLOGIN command
role. The existing runtime reader cannot read this table or mutate it. Request/owner
hashes are immutable to the command role. No clinical response bodies are stored.
No product mutation endpoints are introduced in Phase 1. Phase 2 must bind a scoped
writer and add the endpoint's Cedar action before its commands can be admitted.
The optional Valkey accelerator remains deferred; PostgreSQL is authoritative (ADR 032).

Run the unit checks with:

    uv run --all-packages pytest services/api/tests/test_idempotency.py services/api/tests/test_mutation_store.py

Hosted CI applies all migrations to real PostgreSQL and runs
`services/api/tests/sql_idempotency_integration.py` for concurrent unique admission,
owner-controlled completion, tenant/actor negative tests and reader denial.
Its metadata artifact contains no clinical records or request content.

The dev Aurora check uses the documented `PYTHONPATH=services/api` and
`services/api/tests/live_idempotency.py`. It applies checksum-verified migrations,
verifies sixteen concurrent attempts produce one owner, checks replay/conflict,
unknown outcomes and real reader credentials, and removes exact probe metadata.
Evidence: [Aurora verification](idempotency-aurora-verification.json).

December 8 deployment checks passed after both hosted CI runs (48075186021 and 48074866546) succeeded at revision `1c210245aa43d5cffc08d79056a58210def75ac8`.
The CDK deployment retained the API's reader secret and the closed FHIR window.
The full rollback-only schema check verified 27 forced-RLS tables, 31 composite
foreign keys, clinical constraints and explicit reader denial of mutation metadata.
Real browser OAuth/PKCE, CSRF/session negative checks and web-to-database tracing
passed; the temporary identity was removed. See
[deployment evidence](idempotency-deployment-verification.json),
[schema evidence](platform-schema-verification.json) and
[browser evidence](web-verification.json). These checks establish the foundation;
they do not claim a deployed clinical command or its side effects.
