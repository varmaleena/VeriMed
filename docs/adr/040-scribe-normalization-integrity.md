# ADR 040: Canonical scribe text, source links and pinned evidence

Date: 2026-12-10
Status: Accepted for the Phase 2 HealthScribe adapter; pipeline acceptance pending.

Normalize the documented Conversation and ClinicalDocumentation objects, retaining
provider segment IDs, per-word alternatives/confidence and summary evidence links.
Unknown or overlapping speakers remain unresolved; do not guess clinical roles.
Uncited/dangling source links remain explicitly unresolved, not supported claims.
Build canonical note text from ordered section headings and unchanged summaries.
Offsets are Unicode code points into that exact text, with an explicit contract;
web consumers must convert these offsets before applying UTF-16 editor positions.
Retain original outputs in encrypted, versioned cell storage and pin reads to the
exact S3 version, bucket owner, encryption key and content digest. Reject duplicate
JSON fields, non-finite numbers, invalid timings, bad hashes and invalid spans.
Use a bounded interval sweep for word-to-turn assignment rather than quadratic
scans. All normalization/control spans and metrics contain operational fields only.
The adapter is internal groundwork; no generated encounter or completed phase is claimed.
Sources: https://docs.aws.amazon.com/transcribe/latest/dg/starting-health-scribe-job.html
https://docs.aws.amazon.com/transcribe/latest/APIReference/API_MedicalScribeOutput.html
