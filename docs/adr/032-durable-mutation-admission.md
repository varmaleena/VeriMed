# ADR 032: Durable mutation admission and replay

Date: 2026-12-08
Status: Accepted for the Phase 1 command foundation; product commands arrive in later phases.
Authorize every attempt before looking up any receipt, including retries.
Require a UUIDv4 Idempotency-Key and bind its hash to tenant, actor, registered operation and exact request fingerprint.
Use PostgreSQL forced tenant-and-actor RLS, a unique key, and confirmed reservation commit before handler admission.
Retain pending/unknown tombstones; timeouts and uncertain commits never release a key for automatic re-execution.
This provides conservative at-most-once admission, not distributed exactly-once side effects.
Future workers must reconcile by operation_id and use transactional outboxes/idempotent service dispatch.
Replay only typed UUID/state receipts; clinical documents, headers, cookies and exception bodies are not cached.
Compare-and-set completion requires the original private owner token; request fingerprints and ownership are immutable.
Mutation routes must declare operation and authorization action; read-only routes retain their existing behavior.
The current API retains read-only credentials; a separately scoped writer must be bound when commands are introduced.
PostgreSQL is authoritative: the dev API currently uses Data API outside the VPC and has no cell Valkey attachment.
Defer the specified Valkey admission accelerator until private cache wiring exists; never use it to bypass PostgreSQL checks.
Record only fixed outcomes, metrics and manual spans; no keys, actor IDs, request bodies or hashes in telemetry.
Fallback: return an unavailable/unknown problem response and preserve the durable tombstone for reconciliation.
Decode native Data API records for mutation RETURNING results; JSON formatting is limited to SELECT results.
Source: https://docs.aws.amazon.com/rdsdataservice/latest/APIReference/API_ExecuteStatement.html
