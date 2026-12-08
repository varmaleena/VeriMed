# ADR 030: Shared reference-provider quotas

Date: 2026-12-08
Status: Accepted; separate-account hub deployment remains an external acceptance gate.
Per-process pacing cannot enforce a provider budget across concurrent reference workers.
Use a hub-owned DynamoDB on-demand table with atomic conditional counter increments.
The non-VPC worker reaches its regional AWS endpoint without a NAT gateway or Valkey ingress.
RxNorm and RxClass share eight attempts per fixed second; openFDA gets 100/minute and 400/day.
These conservative limits leave headroom across adjacent windows under documented no-key quotas.
Count every HTTP retry; do not refund ambiguous failures or bypass an unavailable quota store.
Quota exhaustion and store failures return UNVERIFIED with fixed, distinct reason codes.
Keys contain only provider/window identifiers; values contain counters and TTL, never drug or tenant input.
TTL cleans up storage; the window key enforces logical expiry without waiting for TTL deletion.
Use the existing hub CMK, PITR, table-scoped UpdateItem, retention and deletion protection.
Do not replace/restore counters into service mid-window without a provider cooldown through the longest window.
A temporary cell-side table tests counters only; it does not deploy the hub service into the cell.
Fallback: stop fresh provider fetches and return UNVERIFIED; retain only validated fresh cache hits.
Source: https://lhncbc.nlm.nih.gov/RxNav/TermsofService.html
Source: https://open.fda.gov/apis/authentication/
Source: https://docs.aws.amazon.com/amazondynamodb/latest/APIReference/API_UpdateItem.html
