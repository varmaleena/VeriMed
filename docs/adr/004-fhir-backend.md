# 004 — FHIR backend

Status: Accepted; updated 2026-12-08 after the complete PostgreSQL-backed HAPI run.
Decision: GO for HAPI FHIR with PostgreSQL as the cost-controlled default backend.
HealthLake remains an explicitly configured AWS-managed option for funded tenant cells.
The hosted HAPI benchmark loaded all fifty generated patients in 103.959 seconds.
Evidence: [complete HAPI metrics](../spikes/s4-hapi.json), GitHub run 45115299510.
The earlier HealthLake job imported 76,809 resources with zero rejects in 3,831 seconds.
Its sandbox deployment took 208 seconds, with an estimated $1 spike cost.
Evidence: [HealthLake metrics](../spikes/s4-healthlake.json).
These runs used different generated cohorts and environments; they are not a controlled speed comparison.
The recovered local H2 run with 23 patients is historical partial evidence, not an acceptance result.
The maintained Synthea security rebuild must pass generation and complete import regressions separately.
Keep authentication, tenant authorization, transport validation and fail-closed behavior across backends.
Do not infer that a deployed HAPI tenant store exists from the hosted CI benchmark.
Fallback: HealthLake through CDK, subject to an explicit operating window and available funding.
The approved HealthLake demo window has expired; recreation for recording remains unscheduled.
