# ADR 037: Categorical browser errors through an authenticated tunnel

Date: 2026-12-09
Status: Implementation; deployed receipt/privacy acceptance required before completion.

Use the Next.js Sentry SDK only for manually classified browser/render failures.
Pin registry-verified 11.22.0, eligible under the existing seven-day package-age rule.
Disable default integrations and all automatic data collection, logs, metrics and tracing.
Do not enable replay, profiling, exception stacks, source scraping or source maps.
Rebuild client events from two fixed codes and discard scope/exception/request data.
Send through an authenticated same-origin BFF route; keep the existing strict CSP.
Require unexpired clinical roles and reject attachments/non-event/oversized envelopes.
The server regenerates event IDs, timestamps and source provenance from deployment config.
Never forward browser headers, client IPs, user fields, notes or vendor-selected URLs.
Store only the ingestion DSN in an IaC-owned empty encrypted secret; no account token.
Keep clinical page behavior independent of SDK, destination or vendor failure.
Verify a real browser event and its exact remote privacy shape; an event ID is insufficient.
Sources: https://docs.sentry.io/platforms/javascript/guides/nextjs/manual-setup/
https://docs.sentry.io/platforms/javascript/configuration/options/
