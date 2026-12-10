"""Minimal coded FHIR context; direct identifiers and narrative never reach a model."""

import re
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlencode, urlsplit

import httpx
from botocore.auth import SigV4Auth  # type: ignore[import-untyped]
from botocore.awsrequest import AWSRequest  # type: ignore[import-untyped]
from opentelemetry import trace
from pydantic import BaseModel, ConfigDict, Field

from .generation import ClinicalFact, PatientContext

tracer = trace.get_tracer("verimed.simulator.fhir")
SYSTEMS = frozenset(
    {
        "http://snomed.info/sct",
        "http://www.nlm.nih.gov/research/umls/rxnorm",
        "http://loinc.org",
        "http://hl7.org/fhir/sid/icd-10-cm",
        "http://hl7.org/fhir/sid/icd-10",
    }
)


class ContextUnavailable(RuntimeError):
    def __init__(self) -> None:
        super().__init__("FHIR_CONTEXT_UNAVAILABLE")


class FhirContextConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    endpoint: str
    region: str = Field(pattern=r"^[a-z]{2}-[a-z]+-[0-9]+$")
    expires_at: datetime


def coded_facts(resources: list[dict[str, Any]], field: str) -> list[ClinicalFact]:
    result: list[ClinicalFact] = []
    seen: set[tuple[str, str]] = set()
    for resource in resources:
        concept = resource.get(field, {})
        for coding in concept.get("coding", []) if isinstance(concept, dict) else []:
            system, code, display = (
                coding.get(key) for key in ("system", "code", "display")
            )
            if (
                system not in SYSTEMS
                or not isinstance(code, str)
                or not re.fullmatch(r"[A-Za-z0-9.+-]{1,80}", code)
                or not isinstance(display, str)
                or not 1 <= len(display) <= 240
                or (system, code) in seen
            ):
                continue
            seen.add((system, code))
            result.append(ClinicalFact(system=system, code=code, display=display))
    if len(result) > 20:
        raise ContextUnavailable()
    return result


def minimize_context(
    patient: dict[str, Any],
    conditions: list[dict[str, Any]],
    medications: list[dict[str, Any]],
    allergies: list[dict[str, Any]],
) -> PatientContext:
    birth = patient.get("birthDate", "")
    age: int | None = None
    if isinstance(birth, str) and re.fullmatch(
        r"[0-9]{4}(?:-[0-9]{2}(?:-[0-9]{2})?)?", birth
    ):
        candidate = datetime.now(UTC).year - int(birth[:4])
        age = candidate if 0 <= candidate <= 125 else None
    age_band = (
        "unknown"
        if age is None
        else "child"
        if age < 13
        else "adolescent"
        if age < 18
        else "adult"
        if age < 65
        else "older_adult"
    )
    gender = patient.get("gender")
    return PatientContext.model_validate(
        {
            "age_band": age_band,
            "gender": gender
            if gender in {"male", "female", "other", "unknown"}
            else "unknown",
            "conditions": coded_facts(conditions, "code"),
            "medications": coded_facts(medications, "medicationCodeableConcept"),
            "allergies": coded_facts(allergies, "code"),
        }
    )


class HealthLakeContext:
    def __init__(self, session: Any, config: FhirContextConfig) -> None:
        self.session, self.config = session, config
        endpoint = urlsplit(config.endpoint.rstrip("/"))
        if (
            endpoint.scheme != "https"
            or endpoint.netloc != "healthlake." + config.region + ".amazonaws.com"
            or not re.fullmatch(r"/datastore/[0-9a-f]{32}/r4", endpoint.path)
            or endpoint.query
            or endpoint.fragment
        ):
            raise ContextUnavailable()
        self.base = config.endpoint.rstrip("/")

    def read(self, patient_id: str) -> PatientContext:
        if not re.fullmatch(r"[A-Za-z0-9.-]{1,64}", patient_id):
            raise ContextUnavailable()
        if (
            self.config.expires_at.tzinfo is None
            or datetime.now(UTC) >= self.config.expires_at
        ):
            raise ContextUnavailable()
        with tracer.start_as_current_span(
            "simulator.fhir.context",
            record_exception=False,
            set_status_on_exception=False,
        ):
            try:
                credentials = self.session.get_credentials()
                if credentials is None:
                    raise ContextUnavailable()
                with httpx.Client(
                    timeout=20, follow_redirects=False, trust_env=False
                ) as client:

                    def get(path: str) -> dict[str, Any]:
                        url = self.base + "/" + path
                        request = AWSRequest(
                            method="GET",
                            url=url,
                            headers={"Accept": "application/fhir+json"},
                        )
                        SigV4Auth(
                            credentials.get_frozen_credentials(),
                            "healthlake",
                            self.config.region,
                        ).add_auth(request)
                        with client.stream(
                            "GET", url, headers=dict(request.headers.items())
                        ) as response:
                            if response.status_code != 200:
                                raise ContextUnavailable()
                            chunks = bytearray()
                            for chunk in response.iter_bytes():
                                chunks.extend(chunk)
                                if len(chunks) > 4 * 1024 * 1024:
                                    raise ContextUnavailable()
                            import json

                            value = json.loads(chunks)
                            if not isinstance(value, dict):
                                raise ContextUnavailable()
                            return value

                    patient = get("Patient/" + patient_id)
                    if (
                        patient.get("resourceType") != "Patient"
                        or patient.get("id") != patient_id
                    ):
                        raise ContextUnavailable()
                    groups: list[list[dict[str, Any]]] = []
                    for kind in (
                        "Condition",
                        "MedicationRequest",
                        "AllergyIntolerance",
                    ):
                        bundle = get(
                            kind
                            + "?"
                            + urlencode({"patient": patient_id, "_count": 100})
                        )
                        if bundle.get("resourceType") != "Bundle":
                            raise ContextUnavailable()
                        # Incomplete chart retrieval is visible as unavailability, never 'no allergies'.
                        if any(
                            link.get("relation") == "next"
                            for link in bundle.get("link", [])
                        ):
                            raise ContextUnavailable()
                        rows = [
                            entry["resource"]
                            for entry in bundle.get("entry", [])
                            if entry.get("resource", {}).get("resourceType") == kind
                        ]
                        for row in rows:
                            reference = (
                                row.get("subject") or row.get("patient") or {}
                            ).get("reference", "")
                            if reference not in {
                                "Patient/" + patient_id,
                                self.base + "/Patient/" + patient_id,
                            }:
                                raise ContextUnavailable()
                        groups.append(rows)
                    return minimize_context(patient, *groups)
            except Exception:  # noqa: BLE001 -- Never expose FHIR bodies, signed headers or patient identifiers in failures.
                raise ContextUnavailable() from None
