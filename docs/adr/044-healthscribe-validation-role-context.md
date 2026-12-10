# ADR 044: HealthScribe validation and dedicated outputs

Status: Accepted; real encrypted job completed

The original job failed HealthScribe output-write validation.
HeadBucket requires ListBucket without prefix conditions on the exact buckets.
The data role explicitly includes GenerateDataKeyWithoutPlaintext on the existing key.
The owner approved documented account-and-region Transcribe SourceArn trust.
That trust change alone did not resolve output-write validation.
HealthScribe requires service-selected validation writes outside tenant job-name prefixes.
Place those writes in a new dedicated, private, encrypted tenant output bucket.
The service can write that bucket, and cannot write original source/generation evidence.
Source reads remain restricted to the tenant input prefix.
Application output reads still require the exact tenant/job prefix, owner, KMS key and version.
S3 native EventBridge configuration wakes callback reconciliation; a schedule covers missed events.
The real probe completed with 23 turns, 280 words, 21 resolved evidence links, zero unresolved links.
Speech plus Polly estimate was USD 0.186684499; model/guardrail charges remain additional.
Source: https://docs.aws.amazon.com/transcribe/latest/dg/health-scribe-encryption-customer.html
