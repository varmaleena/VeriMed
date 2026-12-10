"""Export normalized scribe storage contracts; contains no runtime clinical content."""

import json
from pathlib import Path

from app.ingestion.healthscribe import BoundAudio, JobSnapshot
from app.ingestion.normalizer import NormalizedScribe

if __name__ == "__main__":
    for name, model in (
        ("scribe-normalization", NormalizedScribe),
        ("scribe-job", BoundAudio),
        ("scribe-job-state", JobSnapshot),
    ):
        Path("packages/api-client/" + name + ".schema.json").write_text(
            json.dumps(model.model_json_schema(), indent=2) + "\n",
            encoding="utf-8",
        )
