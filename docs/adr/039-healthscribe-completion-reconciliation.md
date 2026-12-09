# ADR 039: Reconcile HealthScribe completion instead of assuming a native event

Date: 2026-12-09
Status: Accepted design; Phase 2 implementation and live verification pending.

The current AWS event guide limits Transcribe Job State Change to
StartTranscriptionJob. Its event catalog does not list async MedicalScribe jobs.
Do not wire HealthScribe callbacks to an invented native completion event.
Use a bounded Step Functions callback task and store its token encrypted outside
execution/log payloads accessible to clinical clients. S3 output-object events can
wake an IAM-only reconciler; GetMedicalScribeJob is authoritative for completion.
An EventBridge scheduled reconciliation handles missed/best-effort events.
SendTaskSuccess only after both expected outputs are validated in the exact bucket
and job prefix. Duplicate callbacks are harmless; never complete another tenant/job.
Set task timeout and heartbeat deadlines; exhausted jobs become FAILED with a fixed
reason. Keep tokens, signed URLs, transcript text and provider error text out of logs.
Transcribe enrichment can use its documented native event plus reconciliation.
Sources: https://docs.aws.amazon.com/transcribe/latest/dg/monitoring-events.html
https://docs.aws.amazon.com/eventbridge/latest/ref/events-ref-transcribe.html
https://docs.aws.amazon.com/transcribe/latest/APIReference/API_MedicalScribeJob.html
https://docs.aws.amazon.com/step-functions/latest/dg/connect-to-resource.html
