# Current development checkpoint

The existing public website is https://dgk7i2snnkp21.cloudfront.net.
UI release cedc5d9500cfb6251750f7996e8b9da054c1399f is deployed and live-browser verified.
Cognito classic branding is deployed; pool/client unchanged. Only existing AWS account 160885292760 is authorized.
User cancelled request-demo/private-access marketing; keep site reachable with authenticated clinical data.
Owner explicitly approved HealthScribe trust scoped to the existing account and region.
The original evidence bucket is retained; a dedicated encrypted output bucket resolved validation writes.
Live FHIR→Bedrock→Polly→HealthScribe component proof passed; see docs/phase2-generation-verification.json.
342 Python tests passed; current generated OpenAPI includes ingestion/status/evidence/audio routes.
New source includes migration 005, separate worker/admission roles, durable jobs/outbox,
Step Functions callbacks, worker, simulator page, read-only workspace and authenticated range audio.
These new runtime/workspace changes are NOT YET DEPLOYED and do not complete Phase 2.
CDK runtime security test passed; source-storage test passed after native CfnBucket EventBridge config.
Last combined ARM bundle .phase1-api/6ee1e48c9ffa458a8e3f9e7c9a1e823c/bundle is STALE after subsequent edits.
Rebuild with scripts/Build-ApiBundle.ps1 -IncludeSimulator; do not bypass source-manifest verification.
Then deploy with scripts/deploy_ingestion.py, bootstrap via services/api/bootstrap_ingestion.py,
bind using scripts/bind_ingestion.py, and build/deploy web via verified GitHub Linux artifact.
Current branch codex/encounter-ingestion, draft PR 6. UI cedc5d9 pushed; new Phase 2 files uncommitted.
HealthLake auto-teardown remains Dec 11 12:53:30.862 UTC (18:23:30.862 IST). Do not extend silently.
Continue one phase at a time. Phases 3–7 not implemented. Never claim finished audit/sign-off/MSP functionality.
