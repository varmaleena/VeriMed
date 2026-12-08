import hashlib
import json
import subprocess
from pathlib import Path

import pytest
from simulator import synthea
from simulator.synthea import failure_category, generate, prepare


def test_validation_diagnostics_never_serialize_unknown_error_content() -> None:
    assert (
        failure_category(
            ValueError("Synthetic chart has an unresolved internal reference")
        )
        == "UNRESOLVED_REFERENCE"
    )
    assert (
        failure_category(ValueError("unit-private-clinical-marker"))
        == "GENERATION_UNAVAILABLE"
    )


def test_java_failure_never_exposes_clinical_stderr(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    jar = tmp_path / "unit.jar"
    jar.write_bytes(b"unit-jar")
    monkeypatch.setattr(
        synthea, "SYNTHEA_SHA256", hashlib.sha256(jar.read_bytes()).hexdigest()
    )
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(
            args, 1, stderr=b"unit-private-clinical-marker OutOfMemoryError"
        ),
    )
    with pytest.raises(RuntimeError) as failure:
        generate(jar, tmp_path / "output", 1)
    assert str(failure.value) == "SYNTHEA_OutOfMemoryError"
    assert "unit-private-clinical-marker" not in str(failure.value)


def test_unverified_jar_never_runs_java(tmp_path: Path) -> None:
    jar = tmp_path / "invalid.jar"
    jar.write_bytes(b"unit-not-a-real-jar")
    with pytest.raises(ValueError):
        generate(jar, tmp_path / "output", 1)
    assert not (tmp_path / "output").exists()


def test_unresolved_reference_does_not_publish_partial_dataset(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    (source / "bundle.json").write_text(
        json.dumps(
            {
                "resourceType": "Bundle",
                "type": "transaction",
                "entry": [
                    {
                        "fullUrl": "urn:uuid:unit",
                        "resource": {"resourceType": "Patient", "id": "unit"},
                    },
                    {
                        "resource": {
                            "resourceType": "Procedure",
                            "id": "unit-procedure",
                            "subject": {"reference": "urn:uuid:missing"},
                        }
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    destination = tmp_path / "resources.ndjson"
    with pytest.raises(ValueError):
        prepare(source, destination, 1)
    assert not destination.exists()
    assert not list(tmp_path.glob("synthea-*.sqlite*"))
    assert not list(tmp_path.glob("*.partial"))


def test_prepare_rewrites_actual_bundle_references(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    (source / "bundle.json").write_text(
        json.dumps(
            {
                "resourceType": "Bundle",
                "type": "transaction",
                "entry": [
                    {
                        "fullUrl": "urn:uuid:unit",
                        "resource": {"resourceType": "Patient", "id": "unit"},
                    },
                    {
                        "resource": {
                            "resourceType": "Observation",
                            "id": "unit-observation",
                            "subject": {"reference": "urn:uuid:unit"},
                        }
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    destination = prepare(source, tmp_path / "resources.ndjson", 1)
    rows = [json.loads(line) for line in destination.read_text().splitlines()]
    observation = next(row for row in rows if row["resourceType"] == "Observation")
    assert observation["subject"]["reference"] == "Patient/unit"


@pytest.mark.parametrize(
    "bound", ["MAX_BUNDLE_BYTES", "MAX_COHORT_BYTES", "MAX_RESOURCE_BYTES"]
)
def test_prepare_keeps_size_limits_and_removes_partial_spools(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bound: str
) -> None:
    source = tmp_path / "source"
    source.mkdir()
    (source / "bundle.json").write_text(
        json.dumps(
            {
                "resourceType": "Bundle",
                "type": "transaction",
                "entry": [
                    {
                        "fullUrl": "urn:uuid:unit",
                        "resource": {"resourceType": "Patient", "id": "unit"},
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(synthea, bound, 1)
    destination = tmp_path / "resources.ndjson"
    with pytest.raises(ValueError):
        prepare(source, destination, 1)
    assert not destination.exists()
    assert not list(tmp_path.glob("synthea-*.sqlite*"))
    assert not list(tmp_path.glob("*.partial"))
