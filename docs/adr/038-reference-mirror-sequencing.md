# ADR 038: Sequence durable reference mirroring with the drug-label corpus

Date: 2026-12-09
Status: Accepted implementation sequencing; mirror remains required.

Phase 1 explicitly requires private RxNorm/RxClass access and a Valkey cache.
Its named acceptance check is a real private normalization from the cell.
Those checks now pass; a durable Postgres mirror has not been implemented.
Keep that limitation visible instead of making an additional mirror an implicit
prerequisite for Phase 2 encounter ingestion, which does not use drug-label RAG.
Implement the durable public-reference mirror alongside Phase 4 DailyMed label
ingestion, source-span dose references and the hub label-retrieval corpus.
Until then, serve fresh source-cited references only; a cache miss reaches the
real provider and an unavailable provider yields UNVERIFIED, never stale approval.
Do not treat the Valkey cache as a durable store or claim mirror acceptance.
The mirror must stay in hub-owned Aurora, contain no patient queries/identifiers,
and use scoped runtime roles, version/checksum provenance and real integration tests.
This changes sequencing, not the full-project storage or safety requirement.
Sources: docs/06_PHASES.md Phase 1 and Phase 4; docs/03_DATA_AGENTS_API.md sections 1/7.
