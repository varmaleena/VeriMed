# Browser error reporting verification

The implementation uses two categorical failure codes. It never submits original
exception objects, clinical content, user identity, request headers or cookies.
Default integrations, replay, profiling and automatic tracing are disabled.

Run the local contract tests with `pnpm --filter @verimed/web test`. Tests exercise
scope scrubbing, envelope-kind/size bounds, release matching, session/role/origin
checks and destination restrictions. These tests do not prove remote delivery.

In the existing authorized account and Sentry organization:

```powershell
./scripts/Enable-WebErrorReporting.ps1 -Target capgemini-el/chartvigil-web -CreateProject
# Deploy a verified Linux web artifact with scripts/deploy_web.py.
$env:PYTHONPATH = "services/api"
.venv/Scripts/python.exe services/api/web_probe.py --browser --browser-error-target capgemini-el/chartvigil-web
```

The verifier observes an actual SDK event, tests the authenticated forwarding
boundary, retrieves the exact remote receipt, checks privacy and finds its bounded
CloudWatch span. It removes its temporary Cognito identity. Only public receipt
metadata goes to `docs/sentry-browser-verification.json`; request packets and
credentials must never be saved. A local test pass is not a deployed acceptance.

One retained destination secret adds approximately $0.40/month before requests;
it reuses the existing CMK. No account token is deployed. See ADR 037.

The 202 response includes an opaque `X-Error-Report-ID` receipt header. The
verifier correlates that server-generated ID with the exact Sentry event; it
does not await the SDK's unused keepalive response body. The same ID remains
in the JSON response. No clinical identifiers are included in either receipt.
Responsive shell checks save metadata separately in `web-shell-verification.json`.
Diagnostic subsets may use `--no-shell-flow`; these are explicitly NOT_RUN in the
combined report and cannot replace the full final browser regression.
