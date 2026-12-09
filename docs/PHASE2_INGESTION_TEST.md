# Phase 2 ingestion groundwork

The accepted dev-platform baseline is recorded in `phase1-verification.json`.
This slice adds internal HealthScribe submission/status, canonical normalization,
pinned encrypted S3 reads and a deployed evidence bucket/service role. It does not
expose a simulator/import endpoint or claim a generated encounter yet.

Run focused checks:

```powershell
.venv/Scripts/python.exe -m pytest -q services/api/tests/test_scribe_normalizer.py services/api/tests/test_healthscribe_adapter.py services/api/tests/test_scribe_storage.py
.venv/Scripts/python.exe -m mypy --strict services/api/app/ingestion
./scripts/Deploy-IngestionAssets.ps1 -SynthOnly
.venv/Scripts/python.exe services/api/verify_ingestion_assets.py
```

Deployment binds the existing account, stable tagged cell, deployed tenant UUID
and actual Aurora encryption key. It introduces no compute or new encryption key.
The retained, private bucket has versioning, access logging, seven-year source
retention and Glacier Instant Retrieval after ninety days. Input creation requires
conditional writes; HealthScribe trust is scoped to the cell's tenant job prefix.
These are configuration checks, not an overwrite simulation or a successful job.
`ingestion-assets-verification.json` therefore states LIVE_JOB_PENDING.

Unit tests alone substitute AWS/provider outputs. They cover wrong tenant/job,
changed input after an uncertain submission, foreign output URLs, malformed and
duplicate JSON, missing/wrong versions or keys, ambiguous speakers, invalid timing
and confidence, exact Unicode spans, checksum tampering and payload-free metrics.
No source content, signed URLs or provider error text belongs in diagnostic reports.

Next work in this phase: live model-generated plan/dialogue, Polly rendering,
Transcribe enrichment, durable callbacks/normalizers/writes, authenticated import
and simulator APIs, progress UI and the read-only audio/transcript workspace.
The phase closes only after ten real encounters and its failure/cost checks pass.
