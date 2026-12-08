"""Export command receipt types without creating a product mutation endpoint."""

import json
from pathlib import Path

from app.idempotency import MutationReceipt

if __name__ == "__main__":
    Path("packages/api-client/mutation.schema.json").write_text(
        json.dumps(MutationReceipt.model_json_schema(), indent=2) + "\n",
        encoding="utf-8",
    )
