# Phase 1 error reporting

The API reports only `API_UNAVAILABLE`; an internal smoke test may report
`TELEMETRY_SELF_TEST`. Neither accepts free text. Unknown events are dropped.
The SDK envelope test injects a sensitive marker into user, request, extra,
breadcrumb and exception context, then checks the serialized event excludes it.

Run `.venv\Scripts\python.exe -m pytest services/api/tests/test_error_reporting.py -q`.
There is no new public telemetry endpoint. Existing request authentication is unchanged.
The existing structured `request_failed` log now uses a fixed error code rather than
an exception class name. Automatic SDK integrations are disabled.

The API destination is now the dedicated `capgemini-el/chartvigil-api` project.
CDK owns a retained, CMK-encrypted empty destination secret and an exact runtime read
grant. The operator command copies its active hosted-US DSN into the secret without
printing it. Vendor account tokens stay in the Sentry CLI credential store.

After building the locked ARM API bundle, deploy with:

    ./scripts/Deploy-CellTracing.ps1 -BundlePath <bundle> -EnableErrorReporting
    $env:PYTHONPATH = "services/api"
    .venv/Scripts/python.exe services/api/sentry_destination.py capgemini-el/chartvigil-api
    .venv/Scripts/python.exe services/api/sentry_probe.py capgemini-el/chartvigil-api

Later runs of the deployment helper preserve an existing reporting binding. It records
the source commit in the Lambda configuration; only a validated commit and environment
survive the SDK scrubber. Cold-start configuration errors and flush failures cannot
replace clinical responses. The empty secret can be populated after a process starts;
the first subsequent error retries initialization.

The self-test invokes the real deployed application initializer through an exact IAM-only
Lambda event, defined in `packages/api-client/telemetry-self-test.schema.json`.
There is no HTTP test route or user-selected error text. The verifier looks up the
exact emitted event, checks the received privacy shape and validates its issue receipt.
An SDK event ID alone is still insufficient evidence.

The first receipt revealed Sentry-derived network geolocation despite IP scrubbing.
The setup command now preserves existing advanced rules and adds the documented
`$user.geo.**` removal rule. The new event passed all privacy checks. Only a strictly
validated opaque, server-generated trace context is accepted in Sentry's normalized
response; the actual SDK envelope test proves request/scope contexts are removed.
Evidence: [API receipt](sentry-api-verification.json), issue
[CHARTVIGIL-API-1](https://capgemini-el.sentry.io/issues/7889213486/).
Earlier diagnostic events can retain derived AWS-egress geography; no clinical records
or patient identifiers were involved. Scrubbing rules are not retroactive.

Exception stacks and source context are intentionally excluded under ADRs 020/033,
so source maps are not applicable to these categorical Python events. This does not
claim readable exception stacks. CloudWatch remains the distributed trace/log system.
Only dev is deployed; production promotion still requires the remaining phase gates.

Remote browser delivery now passes: see sentry-browser-verification.json and PHASE1_BROWSER_ERROR_TEST.md. Hosted web/API/authorization/database tracing
passed on December 8; web-verification.json records the trace and privacy checks.

One retained secret adds approximately $0.40/month plus request charges, using the
existing CMK; incremental validation is estimated below $0.10, not measured billing.
Pricing verified against https://aws.amazon.com/secrets-manager/pricing/.
