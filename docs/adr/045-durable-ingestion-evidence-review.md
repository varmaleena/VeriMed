# ADR 045: Durable ingestion admission and evidence review slice

Status: Implemented; deployed acceptance pending

Use metadata-only Standard Step Functions tasks with an encrypted callback-token table.
S3 output events wake reconciliation; a one-minute scan handles best-effort event loss.
Validate provider completion and encrypted version-pinned outputs before persistence.
API admission and ingestion workers use separate generated database credentials and RLS roles.
Only the migration operator uses the admin credential; product functions do not receive it.
Persist source-bound turns, words, note hash, links and READY_FOR_AUDIT in one transaction.
Idempotent command receipts and deterministic execution names prevent duplicate admission.
A durable database outbox repairs uncertain StartExecution calls without a new encounter.
Development admission permits two active jobs and twenty requests per day.
Native authenticated range playback and a transcript-segment timeline ship before WaveSurfer.
Audio access stays behind Cognito/Cedar/RLS and a same-origin BFF; no public S3 tickets.
The native player is a slice deviation, not full Phase 2 acceptance.
Injection operators, organic labeling, alternate ASR and ten-encounter acceptance remain outstanding.
The existing account permits ten total/unreserved Lambda executions. Apply the
existing development-only unreserved-concurrency exception; admission still limits
active generated encounters to two. Production capacity remains a release gate.
