# ADR 033: Private categorical Sentry delivery

Date: 2026-12-08
Status: Accepted; remote verification recorded separately.

Retain ADR 020's closed operational-code events rather than capturing exceptions or requests.
Permit only validated deployment environment and exact commit SHA as additional metadata.
CDK owns a retained CMK-encrypted empty destination secret and an exact runtime read grant.
The authorized setup command copies the active hosted-US DSN from Sentry into that secret.
Sentry account tokens remain in the vendor CLI's credential store and never enter AWS.
Server-side IP scrubbing does not remove derived geography; add `$user.geo.**` removal.
Retry SDK configuration on an error if an initially empty destination was later populated.
Flush bounded error delivery before Lambda freezes; an SDK event ID is not a receipt.
Verify the exact emitted event through Sentry's authenticated API and inspect its privacy shape.
The self-test is an exact IAM-only Lambda event, with no public HTTP route or arbitrary text.
This trades source stack diagnostics for a smaller disclosure surface; source maps do not apply.
Retain the tested Python SDK 2.75.0; the verified current 3.0.2 major upgrade needs a separate privacy migration.
Browser error reporting remains a separate task; CloudWatch owns the existing distributed traces/logs.
AWS references: CloudFormation SecretsManager Secret; GetSecretValue; PutSecretValue (verified December 8).
Sentry references: https://docs.sentry.io/ai/agent-setup/get-started/ and Python configuration/options.
