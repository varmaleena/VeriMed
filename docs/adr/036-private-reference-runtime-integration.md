# ADR 036: Private reference runtime integration corrections

Date: 2026-12-09
Status: Accepted; live acceptance remains required.

The initial endpoint-DNS request was denied before reaching the reference runtime.
Connect to the validated VPCE hostname but explicitly sign the canonical API Host.
The next live request reached CKS without widening any endpoint or API policy.
Return only allowlisted gateway error categories; never reflect response bodies.
The reference then failed closed with REFERENCE_QUOTA_UNAVAILABLE.
The worker's UpdateItem grant did not include KMS access for the CMK-encrypted table.
Allow Encrypt/Decrypt on the exact hub key only through regional DynamoDB,
constrained to the quota table and account in the encryption context.
Do not grant direct key use, table reads, other table writes or clinical access.
Assert these conditions in synthesized policies and rerun real private acceptance.
Sources: https://docs.aws.amazon.com/apigateway/latest/developerguide/apigateway-private-api-test-invoke-url.html
https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/encryption.usagenotes.html
