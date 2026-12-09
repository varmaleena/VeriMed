# ADR 034: Owner-approved existing-account development

Date: 2026-12-09
Status: Accepted for development only.

The owner requested completing the application using the already associated AWS account.
Do not create management, hub or tenant accounts or change organization/billing membership.
Host the development hub and cell in separately named stacks, VPCs, roles and data stores.
Use explicit `singleAccountDev=true` only with `env=dev` and matching configured account IDs.
Production/demo deployment defaults retain the separate-account requirement.
Keep tenant RLS, Cedar, encryption, private ingress, scoped roles and synthetic-only data.
Prove real PrivateLink reachability and role/endpoint denial within the existing account.
Those checks do not prove a cross-account trust boundary or account-per-tenant isolation.
Adapt dev acceptance to report this limitation; preserve the production topology and gates.
The MSP console may demonstrate stack lifecycle within this account, not creation of accounts.
Two-account footage and cross-account acceptance remain unmet submission requirements.
Use current pricing, bounded service sizes and explicit teardown instructions for new resources.
