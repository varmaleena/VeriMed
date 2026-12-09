# Phase 0 blockers

## Existing-account direction — 2026-12-09

The owner explicitly requested completing development in the existing associated account.
Management/hub account signup is stopped; no organization or billing membership changes
are authorized by this development exception. ADR 034 permits same-account dev stacks
with private networking and scoped identities. Separate-account credentials no longer
block dev implementation, but cross-account isolation and two-account submission footage
must remain reported as unverified. Earlier separate-account deployment blockers below
describe the original production topology, not the newly authorized dev scope.

## Existing-account verification update — 2026-12-09

Private CKS is deployed and its real normalization/cache and caller-denial checks pass.
RxClass and openFDA calls preserve review and partial-coverage states; scoped quota-key
simulation checks deny direct/other-table/other-account access. The new two-day HealthLake
window accepted all 45,036 resources, with fifty patients verified by signed reads.
Browser pagination, authentication/session/origin denial, zero CSP violations and full
web/API/database tracing pass. The deployed API's scrubbed Sentry receipt also passes.
See the current CKS/FHIR/web/Sentry metadata reports. Earlier credential and private-dev
connectivity blockers are resolved under ADR 034; no new account is needed for this work.
Reference mirroring, browser error reporting and final phase acceptance remain unfinished.
The window expires December 11 at 18:23:30 IST; its exact-stack automatic teardown is verified.

## Current verification checkpoint — 2026-12-08

December 9 update: the owner completed Sentry account handoff. The dedicated API project,
encrypted CDK destination and deployed categorical smoke test now pass exact remote
receipt/privacy checks, including removal of Sentry-derived geography. Account tokens
were not deployed. See sentry-api-verification.json and PHASE1_ERROR_REPORTING_TEST.md.
Browser Sentry reporting remains unfinished; earlier statements that no project/DSN
exists are historical. Separate AWS hub credentials/funding and PrivateLink remain blocked.

Durable mutation admission is implemented and revision 004 was applied to the dev Aurora
cluster. Sixteen concurrent real attempts yielded one admission; receipt replay/conflict,
tenant/actor RLS, unknown outcomes and database-level runtime-reader denial passed.
No clinical records were created and exact diagnostic metadata was removed.
See idempotency-aurora-verification.json and ADR 032. Product commands still require
their Phase 2 writer binding and Cedar policies; no fake command endpoint was deployed.
Both hosted CI runs passed and the API was deployed through CDK. The post-deployment
schema/RLS and browser authentication/negative-session/distributed-trace regressions
passed. See idempotency-deployment-verification.json and web-verification.json.

The intermittent cohort-validation failure was reproduced as a valid 47,338,842-byte
patient bundle exceeding the former 32 MiB cap. The bounded disk-backed converter
passed that exact fifty-patient cohort with all references validated and output identical
to the previous transformation when its admission limit alone was raised.
See synthea-large-cohort-verification.json and ADR 031. The scanned image is now promoted;
the deployed task passed an actual fifty-patient run with 56,559 resources in 100.471 seconds.
Object-version, checksum and KMS checks passed; see synthea-bounded-runtime.json and
synthea-bounded-generation-50.json. The earlier image/security records remain historical evidence.

Shared CKS quota enforcement is now implemented in the worker/service wiring and HubCKS IaC.
The real temporary DynamoDB contention/rollover probe passed; its stack was deleted.
See cks-quota-verification.json and ADR 030. Production hub quota deployment and
cross-account service acceptance still require the separate hub account/profile.
Earlier entries listing a shared limiter as unimplemented are historical.

Historical entries below retain the conditions observed on their recorded dates.
Hosted CI is now green at run 47999340156, including clean bootstrap/test, security scans,
schema/RLS and Valkey integration, the patched runtime image, and the complete fifty-patient
HAPI import (121.201 seconds). The former upstream-JAR security and incomplete-HAPI gates
are resolved by the maintained rebuild and saved regression evidence.
The private AWS runtime also generated fifty patients with encrypted, versioned output verified.
Hosted browser sign-in, OAuth/PKCE, origin denial and secure cookies passed; browser CSP
violations are zero after removing the external Google Fonts import. A shared process tracer
fixed separate Next.js bundle state; the complete web/API/authorization/database trace now passes.
Invalid CSRF and altered sessions are rejected, direct origin access is denied, and the
temporary probe identity was removed. Evidence: web-verification.json.
Remaining external gates include separate hub credentials/funding, cross-account PrivateLink,
Sentry project/DSN, alert delivery, and a new approved live FHIR recording window.
Account membership and billing topology have not changed.

## Credit and account-topology verification — 2026-12-08

The owner authorized the contact aliases leevarma2+chartvigil-mgmt@gmail.com and
leevarma2+chartvigil-hub@gmail.com. Neither account has been created or joined to an organization.
AWS Billing GetCredits reports $330.912343 estimated active credit remaining, including a
$35 Application Signals trial credit; service restrictions still apply. Credit sharing is false.
The credit expiry dates returned by AWS are in February–June 2027, superseding the spec's
unverified December 31 assumption for these particular credits. See credit-verification.json.
AWS documents that a standalone account joining an organization mid-month cannot apply its
credits to usage from the joining day through month-end; organization sharing starts next month.
Do not move the credited tenant account or assume its credits fund a new hub in December.
Separate management-account signup still requires owner verification/payment details when requested.
Source: https://docs.aws.amazon.com/awsaccountbilling/latest/aboutv2/useconsolidatedbilling-credits.html

- **Synthea Java dependency security gate (November 22).** The first hosted ARM image build and real generation smoke test succeeded, but Trivy reported 87 HIGH/CRITICAL findings in the upstream v4.0.0 fat JAR. Its Alpine OS and Python packages had zero findings in that run. The gate remains enforced. The upstream master build still declares old FHIR dependencies, so replacing the release with an unpinned master artifact is not a fix. A maintained source build with compatible upgraded dependencies, a zero-HIGH/CRITICAL scan, and real FHIR generation/import regression checks is required before this image can pass acceptance. The earlier ECR scan covered OS packages only and did not establish Java safety.

- **AWS accounts and notifications.** The owner authorized `default` for the dev cell. CDK bootstrap and `CellFoundation` are deployed in `us-east-1`. The separate hub and management accounts, budget alert recipient, and GitHub repository/environment identifiers for OIDC trust remain unspecified. The default CDK bootstrap uses the AWS managed AdministratorAccess execution policy.
- **Remaining spike checks.** AgentCore and HealthLake passed their live AWS runs. HAPI started from the verified WAR on Windows, but the corrected import could not run because the JVM exhausted native memory. Run the prepared 50-patient cohort with its practitioner and hospital bundles on a Docker Compose host with sufficient memory and a fresh PostgreSQL database. Four of the six selected Bedrock aliases reported unavailable agreements despite regional availability and entitlement. Runtime invocation checks remain pending for those four.
- **Hosted CI.** The owner supplied https://github.com/varmaleena/VeriMed on November 22. The repository is reachable and initially had no branches. First push and hosted checks are being established; green CI is not yet claimed.
- **Local end-to-end validation.** GNU Make and a running Docker Engine with Compose v2 are required for clean-clone bootstrap and service health checks.

On November 18, the interrupted native HAPI database was reopened and queried successfully. It contained 23 of the required 50 patients. The server was stopped after the count query. The partial run has no valid completion time. Evidence is saved in docs/spikes/s4-hapi-recovery.json. Run the complete benchmark on a host with Docker Compose, sufficient memory, and a fresh PostgreSQL database.

## Phase 1 operations follow-up

- **Reserved Lambda concurrency.** On November 18, `get-account-settings` in the authorized dev account reported total and unreserved concurrency of 10 in us-east-1. AWS requires 100 executions to remain unreserved when allocating a function reservation. The ledger worker uses the explicit dev-only `ledgerUseUnreserved=true` CDK context. To reserve its intended single execution, obtain a regional quota with at least 101 total executions and enough remaining unreserved capacity; then redeploy without that context. No quota increase was requested automatically.
- **Alarm notifications.** The ledger worker has CloudWatch alarms for execution errors, queued failures and a missing 36-hour heartbeat. Connecting paging/email requires the owner's notification destination and corresponding IaC subscription; alarm state alone is not a paging integration.

## CKS hub account — 2026-11-19

The configured default profile is account 160885292760 (dev cell), and no other profile is recorded.
Organizations describe-organization returned AWSOrganizationsNotInUseException.
Enterprise target: separate management, hub, and tenant-cell accounts, with no PHI in hub storage.
Needed before deployment: an owner-provisioned hub account/profile and CDK deployment role/bootstrap,
or management-account credentials plus a unique owner-supplied hub account contact for authorized account provisioning.
The existing Cognito invitation address is not authorization to use that address as an AWS account contact.
No organization/account/billing changes were made. Hub PrivateLink, authenticated service hosting,
Valkey cache, reference mirror, and deployed cross-account acceptance remain unfinished.
A registered openFDA API key stored in Secrets Manager and a shared quota limiter are needed for sustained service use;
the bounded public-reference smoke probe used the documented no-key allowance.

## CKS cache integration — 2026-11-19

Valkey cache implementation and unit tests are present. Real-server integration cannot run locally:
Docker is unavailable and wsl --list --quiet reports WSL is not installed. Needed: a local Valkey
server (Compose/WSL) or an isolated authorized TLS development cache endpoint reachable by this host.
The GitHub workflow includes a real Valkey service integration check, but no remote/hosted run is configured.
Do not treat cache integration, hub caching deployment, or Phase 1 PrivateLink acceptance as passed.

## CKS private service deployment — 2026-11-19

The private API boundary, authorization tests, OpenAPI and CDK ingress construct are implemented locally.
Deployment still requires the separate hub account/profile, Linux runtime bundle, cell interface-endpoint IDs
and IAM role bindings, and restricted gateway-only Lambda invocation.
The final hub runtime must reach private Valkey/reference storage and public providers without NAT gateways;
that integrated egress/cache topology has not been built or validated. The reusable ingress construct is not
a deployed HubCKS stack. Cross-account SigV4/PrivateLink tests and hosted CI remain unverified.

## CKS runtime update — 2026-11-19

The no-NAT topology and Linux packaging are now implemented and synthesis-tested in HubCKS.
The previous runtime/network design blocker is resolved in code, not verified by deployment.
A hub profile/account and real cell role/endpoint bindings are still required; none were inferred from
the owner's architectural preference. No account/organization was created. Serverless engine-major support
must be confirmed during actual deployment. PrivateLink calls, real Valkey access, reference mirroring,
shared rate limiting, credential rotation and configured alert delivery remain acceptance gates.

## Phase 1 FHIR runner packaging — 2026-11-20

Real local Synthea generation and the 50-patient HealthLake import/read-back passed.
The original Docker/WSL packaging blocker is resolved using the IaC-managed ARM CodeBuild project.
The private hosted task now passes real 1- and 50-patient runs; hosted GitHub CI remains unavailable.
The datastore was deleted at the end of its 2026-11-20T13:04:54Z window and was not recreated.
The deployed transfer stack is independent and retains its KMS key/buckets; input/output lifecycle is seven days.

## Sentry delivery (2026-11-20)

API categorical reporting and an actual SDK-envelope privacy test are implemented. No Sentry project/DSN is configured. Provide the project DSN through deployment configuration and verify a scrubbed remote smoke event. Browser reporting and web-to-API tracing remain unverified. API-to-database tracing passed on November 22. No Sentry remote-delivery claim is made.

## Synthea task progress and FHIR expiry — 2026-11-20

CellSynthea is deployed with an on-demand ARM builder and private Fargate workflow. The first Debian
image had 15 HIGH ECR findings; it was not activated as a task and was deleted. The replacement Alpine
image passed real generation and ECR basic OS scanning with zero findings. Actual 1- and 50-patient
Fargate executions succeeded, including KMS/version/checksum/cohort-count verification. The 50-patient
run produced 65,666 resources in 105.22 seconds. Evidence: docs/synthea-task-verification.json.
The new cohort has not been imported into a new HealthLake datastore; the previous 50-patient import
remains separately verified. HealthLake reported DELETED after the approved test-window teardown.
The approved plan remains to recreate it for recording; recording timing has not been supplied.
Hosted CI, broader Trivy dependency scanning, hub account access and deployed web observability
remain acceptance gates; a successful task does not complete Phase 1.

## Approval service interruption — December 9, resolved for dependency verification

Automatic approval review temporarily could not run because its usage limit was
reached. The frozen pnpm installation was not executed on that attempt; this was
not an unsafe-action determination. After the reported 8 PM reset time passed, the
same escalated approval mechanism accepted a retry and the frozen install passed.
Publishing/deployment still require successful approval for each applicable action.
No alternate permission path was used to bypass the rejected attempt.

## December 9 development baseline accepted

The missing Sentry destination, hosted browser delivery, CKS private deployment and
active FHIR cohort blockers above are resolved for the existing-account dev scope.
See phase1-verification.json for actual evidence and exceptions. No new account or
billing-membership change was made. Durable reference mirroring is scheduled with
the Phase 4 label corpus under ADR 038. Production account separation, production
runtime/rotation and notification delivery remain unverified; these do not turn the
development checkpoint into a production-readiness claim. Phase 2 ingestion and
later clinical workflows remain implementation work, not missing credentials.
