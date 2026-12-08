# ADR 031: Bounded FHIR bundle conversion

Date: 2026-12-08
Status: Accepted; scanned dev image promoted and actual fifty-patient runtime passed on 2026-12-08.
A real Synthea patient bundle was 47,338,842 bytes; its largest resource was 1,125,771 bytes.
The former 32 MiB bundle-file cap intermittently rejected valid fifty-patient cohorts in CI.
Do not truncate clinical history, skip validation, or rerun failures into an unexplained pass.
Raise bundle admission to 128 MiB, cap raw cohort and NDJSON output at 512 MiB, and retain 16 MiB/resource.
Use a task-local SQLite index instead of retaining every patient's resource tree in memory.
Process one bundle at a time, then rewrite and emit one resource at a time in stable identity order.
SQLite is disposable conversion scratch data, not a change to the tenant PostgreSQL datastore.
Use private temporary files in the existing task work directory; close/delete database, journal and partial output on failure.
Task scratch data inherits the runtime's ephemeral-storage encryption; never log resource contents or identifiers.
Keep exact patient-count checks, stable identity assignment, reference resolution and atomic NDJSON publication.
The reproduced cohort converted to 50,464 resources with 288,960,512-byte peak working set on Windows.
That measurement is not a Linux/Fargate memory certification; hosted CI and runtime promotion remain distinct checks.
Both hosted CI runs passed; the new private ARM task generated fifty patients and 56,559 resources in 100.471 seconds with encrypted immutable-output checks passing.
Record only categorical failure diagnostics and metadata in committed evidence.
Fallback: fail generation with a fixed size/validation category and publish no completed dataset.
