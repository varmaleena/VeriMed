# Phase 1 real FHIR import verification

HIPAA-aligned design, synthetic data only.

## December 9 test-window restoration

The existing-account development continuation recreates the approved two-day window
through CellFhirDemo IaC, including its automatic stack teardown. Creation and live
import acceptance now pass. All 45,036 resources were accepted with zero rejected;
signed reads verified all fifty fresh patients. Evidence is in
fhir-current-window-import-verification.json. The active CMK-encrypted store has NLP
disabled and an enabled, exact-stack teardown schedule, verified in
fhir-current-window-verification.json. It ends December 11 at 18:23:30 IST.
The deployed browser passed real 1–20 → 21–40 → 1–20 navigation with changed/restored
patient rows, sign-in/session/origin denials, zero CSP violations and distributed
web→API→authorization→database tracing (web-verification.json). HealthLake is currently
$0.27/datastore-hour: approximately $12.96 over 48 hours, plus other service charges.
Source: https://aws.amazon.com/healthlake/pricing/.

A fresh hosted Synthea run generated fifty patients and 45,036 resources in 102.328
seconds. Exact S3 version, SHA-256 and KMS checks passed; aggregate evidence is in
synthea-current-window-verification.json. Clinical content stays in ignored local
files and the encrypted cell transfer bucket.

After the new window stack finishes, bind its actual datastore and encryption key:

    ./scripts/Bind-FhirWindow.ps1 -BundlePath <verified-api-bundle>

The helper checks the existing account, stable dev-cell tags, identity bindings,
bundle integrity and an active expiry at most 48 hours away. It updates the import
role and API through CDK with security synthesis, retaining tracing/error-reporting
configuration. It never creates a datastore or extends the teardown deadline.
Submit the generated cohort through the loader below and require signed read-back
before claiming the new import passed. Historical results below remain historical.

## Earlier accepted import

The reusable loader submitted 50 real Synthea-generated patients to the existing dev HealthLake store.
The managed import completed with 77,470 resources accepted, zero rejected, and all 50 patients verified
by signed FHIR reads. The actual metadata-only report is fhir-import-verification.json.
This cohort includes provider support resources, so its count differs from the earlier Phase 0 import.

CellFhirImport deployed an encrypted, versioned transfer bucket, access-log destination, retained CMK,
and a HealthLake service role bound to the exact datastore. It does not create a datastore.
Inputs/outputs expire after seven days. The existing HealthLake test-window schedule was not extended:
it ends November 20 at 18:34:54 IST (13:04:54 UTC).
The transfer key remains retained and costs about $1/month until separately retired.

The loader validates the dev account/tenant tags, fixed AWS endpoint, cohort identities and checksum,
requires versioned encrypted input, submits idempotently with strict validation, and fails closed when
provider counts or patient read-back do not match. Raw clinical content, identifiers, credentials,
and source-path-bearing generator output are not logged. OTel spans and import count metrics are emitted.
Private state/config/NDJSON files stay under ignored .phase1-fhir; do not commit them.

Generate a fresh cohort using the verified upstream JAR:

    .venv/Scripts/python.exe services/simulator/run_synthea.py --jar .phase0-synthea/synthea-with-dependencies.jar --output .phase1-fhir/new-cohort --population 50

The upstream artifact is Synthea v4.0.0, SHA-256
ed43c20ad40ba5c3bc724503a5af032715fe3c491620b766148e7c2361e6ecc1.
Use a new output directory. Generation creates real FHIR bundles, normalized NDJSON and a seed/date receipt.
A real one-patient generation was run successfully with the new runner, including seed/date options.
The Java workload is bounded to 1 GiB heap and 30 minutes; requested population is 1–50.
A failed preparation never publishes the final NDJSON path.

Submit/check with explicit deployed configuration and private state:

    $env:PYTHONPATH = "services/simulator"
    .venv/Scripts/python.exe services/simulator/run_fhir_loader.py submit --profile default --source PATH_TO_NDJSON --config PATH_TO_CONFIG --state .phase1-fhir/import-state.json
    .venv/Scripts/python.exe services/simulator/run_fhir_loader.py check --profile default --state .phase1-fhir/import-state.json

The config schema is packages/api-client/fhir-import-job.schema.json. It requires actual tenant,
datastore, transfer bucket/role/key and approved expiry values. No guessed account bindings are supplied.
submit exits after starting a managed job; it does not claim completion. check returns 2 while incomplete
and 0 only after successful resource acceptance and patient read-back.
The hosted Synthea container task is not deployed; the local runner and real managed import did run.

Validation: 163 Python tests passed (13 simulator/loader tests), all 14 CDK tests passed,
Ruff/strict mypy and targeted infrastructure ESLint passed. Hosted CI is still unverified.
Test temporary files use per-run workspace scratch directories to avoid the host's Windows temp ACL issue.
Estimated incremental import/storage spend was $0.05, not an observed billing charge; the already-approved
datastore hourly window is unchanged.
