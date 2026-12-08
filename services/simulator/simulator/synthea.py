"""Synthea v4 runner and FHIR NDJSON preparation. All clinical content comes from Synthea."""

import hashlib
import json
import os
import secrets
import sqlite3
import subprocess
import tempfile
from contextlib import closing
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, uuid4, uuid5

SYNTHEA_SHA256 = "33b36f37163db67d36fb5ff515027fee666933ddad2a37628708abcec4f8005b"
MAX_BUNDLE_BYTES = 134_217_728
MAX_COHORT_BYTES = 536_870_912
MAX_RESOURCE_BYTES = 16_777_216


def failure_category(error: Exception) -> str:
    """Only fixed categories may leave the generation boundary."""
    categories = {
        "Synthetic FHIR bundle exceeds the size bound": "BUNDLE_SIZE_LIMIT",
        "Synthetic FHIR source exceeds the cohort bound": "SOURCE_SIZE_LIMIT",
        "Expected actual Synthea FHIR transaction bundles": "INVALID_BUNDLE_TYPE",
        "Expected one patient per synthetic transaction": "INVALID_PATIENT_BUNDLE",
        "Synthea did not produce enough distinct patients": "INSUFFICIENT_PATIENTS",
        "Synthetic resource is missing its identity": "MISSING_RESOURCE_ID",
        "Synthetic chart has an unresolved internal reference": "UNRESOLVED_REFERENCE",
        "FHIR input size is outside the permitted bounds": "DATASET_SIZE_LIMIT",
        "FHIR resource exceeds the input bound": "RESOURCE_SIZE_LIMIT",
        "FHIR input contains an invalid resource identity": "INVALID_RESOURCE_ID",
        "FHIR import contains duplicate resource identities": "DUPLICATE_RESOURCE_ID",
        "FHIR cohort does not contain the expected patient count": "COHORT_COUNT_MISMATCH",
        "Synthea JAR does not match the verified security rebuild": "UNVERIFIED_JAR",
    }
    known_java = {
        "SYNTHEA_" + name
        for name in (
            "OutOfMemoryError",
            "UnsupportedClassVersionError",
            "NoClassDefFoundError",
            "ClassNotFoundException",
            "PROCESS_EXIT",
        )
    }
    message = str(error)
    return (
        message
        if message in known_java
        else categories.get(message, "GENERATION_UNAVAILABLE")
    )


def generate(jar: Path, output: Path, population: int = 50) -> Path:
    if not 1 <= population <= 50:
        raise ValueError("Synthetic population must be between 1 and 50")
    with jar.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != SYNTHEA_SHA256:
            raise ValueError("Synthea JAR does not match the verified security rebuild")
    output.mkdir(parents=True, exist_ok=False)
    seed, clinician_seed = secrets.randbits(63), secrets.randbits(63)
    reference_date = datetime.now(UTC).strftime("%Y%m%d")
    command = [
        "java",
        "-Xmx1024m",
        "-jar",
        str(jar.resolve()),
        "-p",
        str(population),
        "--generate.only_alive_patients=true",
        "-s",
        str(seed),
        "-cs",
        str(clinician_seed),
        "-r",
        reference_date,
        "-e",
        reference_date,
        "--exporter.baseDirectory=" + str(output.resolve()),
        "--exporter.fhir.export=true",
        "--exporter.fhir.transaction_bundle=true",
        "--exporter.fhir.bulk_data=false",
        "--exporter.hospital.fhir.export=true",
        "--exporter.practitioner.fhir.export=true",
    ]
    # Synthea's normal console output includes synthetic names; do not forward it to app logs.
    result = subprocess.run(
        command,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        timeout=1800,
        check=False,
    )
    if result.returncode:
        # Never forward JVM output: it may contain synthetic clinical content.
        reason = next(
            (
                name
                for name in (
                    "OutOfMemoryError",
                    "UnsupportedClassVersionError",
                    "NoClassDefFoundError",
                    "ClassNotFoundException",
                )
                if name.encode() in result.stderr
            ),
            "PROCESS_EXIT",
        )
        raise RuntimeError("SYNTHEA_" + reason)
    dataset = prepare(output / "fhir", output / "resources.ndjson", population)
    (output / "generation.json").write_text(
        json.dumps(
            {
                "generator": "Synthea v4.0.0 security.1",
                "jar_sha256": SYNTHEA_SHA256,
                "seed": seed,
                "clinician_seed": clinician_seed,
                "reference_date": reference_date,
                "requested_population": population,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return dataset


def prepare(source: Path, destination: Path, population: int = 50) -> Path:
    if destination.exists() or not 1 <= population <= 50:
        raise ValueError("Use a new NDJSON destination and a bounded population")
    paths = sorted(source.glob("*.json"))
    if sum(path.stat().st_size for path in paths) > MAX_COHORT_BYTES:
        raise ValueError("Synthetic FHIR source exceeds the cohort bound")

    def load_bundle(path: Path) -> dict[str, Any]:
        with path.open("rb") as stream:
            raw = stream.read(MAX_BUNDLE_BYTES + 1)
        if len(raw) > MAX_BUNDLE_BYTES:
            raise ValueError("Synthetic FHIR bundle exceeds the size bound")
        bundle = json.loads(raw)
        if (
            not isinstance(bundle, dict)
            or bundle.get("resourceType") != "Bundle"
            or bundle.get("type") not in {"transaction", "batch"}
        ):
            raise ValueError("Expected actual Synthea FHIR transaction bundles")
        return bundle

    def patient_ids(path: Path) -> tuple[list[str], str]:
        bundle = load_bundle(path)
        return (
            [
                entry["resource"]["id"]
                for entry in bundle["entry"]
                if entry["resource"]["resourceType"] == "Patient"
            ],
            str(bundle["type"]),
        )

    support: list[Path] = []
    patients: list[Path] = []
    selected: set[str] = set()
    for path in paths:
        ids, bundle_type = patient_ids(path)
        if not ids:
            support.append(path)
        elif len(ids) != 1 or bundle_type != "transaction":
            raise ValueError("Expected one patient per synthetic transaction")
        elif ids[0] not in selected and len(selected) < population:
            patients.append(path)
            selected.add(ids[0])
    if len(selected) != population:
        raise ValueError("Synthea did not produce enough distinct patients")
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(destination.name + "." + uuid4().hex + ".partial")
    descriptor, spool_name = tempfile.mkstemp(
        prefix="synthea-", suffix=".sqlite", dir=destination.parent
    )
    os.close(descriptor)
    try:
        # Disk-backed indexing keeps only one bundle (then one resource) in memory.
        # This is task-local intermediate data, never a product datastore or log.
        with closing(sqlite3.connect(spool_name)) as database:
            database.execute("PRAGMA cache_size = -2048")
            database.execute(
                "CREATE TABLE resources (address TEXT PRIMARY KEY, payload TEXT NOT NULL)"
            )
            database.execute(
                "CREATE TABLE refs (full_url TEXT PRIMARY KEY, address TEXT NOT NULL)"
            )

            def index_bundle(path: Path) -> None:
                bundle = load_bundle(path)
                for entry in bundle["entry"]:
                    resource = entry["resource"]
                    full_url = entry.get("fullUrl")
                    identity = resource.get("id")
                    if not identity:
                        if not isinstance(full_url, str):
                            raise ValueError(
                                "Synthetic resource is missing its identity"
                            )
                        identity = str(uuid5(NAMESPACE_URL, full_url))
                        resource["id"] = identity
                    address = resource["resourceType"] + "/" + identity
                    payload = json.dumps(resource, separators=(",", ":"))
                    if len(payload.encode()) > MAX_RESOURCE_BYTES:
                        raise ValueError("FHIR resource exceeds the input bound")
                    if full_url:
                        database.execute(
                            "INSERT INTO refs VALUES (?, ?) ON CONFLICT(full_url) DO UPDATE SET address=excluded.address",
                            (full_url, address),
                        )
                    database.execute(
                        "INSERT OR IGNORE INTO resources VALUES (?, ?)",
                        (address, payload),
                    )

            for path in [*support, *patients]:
                index_bundle(path)
            database.commit()

            @lru_cache(maxsize=8192)
            def lookup(ref: str) -> str | None:
                row = database.execute(
                    "SELECT address FROM refs WHERE full_url = ?", (ref,)
                ).fetchone()
                return str(row[0]) if row is not None else None

            def rewrite(value: Any) -> None:
                if isinstance(value, list):
                    for child in value:
                        rewrite(child)
                elif isinstance(value, dict):
                    ref = value.get("reference")
                    if isinstance(ref, str):
                        address = lookup(ref)
                        if address is not None:
                            value["reference"] = address
                        elif ref.startswith("urn:uuid:"):
                            raise ValueError(
                                "Synthetic chart has an unresolved internal reference"
                            )
                    for child in value.values():
                        rewrite(child)

            total = 0
            with temporary.open("xb") as stream:
                for (payload,) in database.execute(
                    "SELECT payload FROM resources ORDER BY address"
                ):
                    resource = json.loads(payload)
                    rewrite(resource)
                    line = (
                        json.dumps(resource, separators=(",", ":"), sort_keys=True)
                        + "\n"
                    ).encode()
                    if len(line) > MAX_RESOURCE_BYTES:
                        raise ValueError("FHIR resource exceeds the input bound")
                    total += len(line)
                    if total > MAX_COHORT_BYTES:
                        raise ValueError(
                            "FHIR input size is outside the permitted bounds"
                        )
                    stream.write(line)
        temporary.rename(destination)
    finally:
        Path(spool_name).unlink(missing_ok=True)
        Path(spool_name + "-journal").unlink(missing_ok=True)
        temporary.unlink(missing_ok=True)
    return destination
