"""Provider fixtures exist only here; product ingestion always reads real output."""

import copy
import hashlib
from typing import Any

import pytest
from app.ingestion.normalizer import (
    NormalizedScribe,
    normalize_healthscribe,
    participant_role,
)
from pydantic import ValidationError
from structlog.testing import capture_logs


def documents() -> tuple[dict[str, Any], dict[str, Any]]:
    return (
        {
            "Conversation": {
                "TranscriptSegments": [
                    {
                        "SegmentId": "unit-1",
                        "BeginAudioTime": 0.1255,
                        "EndAudioTime": 2.0,
                        "Content": "Unit spoken statement.",
                        "ParticipantDetails": {"ParticipantRole": "PATIENT_0"},
                    }
                ],
                "TranscriptItems": [
                    {
                        "Type": "PRONUNCIATION",
                        "BeginAudioTime": 0.2,
                        "EndAudioTime": 0.7,
                        "Alternatives": [
                            {"Content": "Unit", "Confidence": 0.91},
                            {"Content": "Units", "Confidence": 0.08},
                        ],
                    },
                    {
                        "Type": "PUNCTUATION",
                        "BeginAudioTime": 0,
                        "EndAudioTime": 0,
                        "Alternatives": [{"Content": ".", "Confidence": 0}],
                    },
                ],
            }
        },
        {
            "ClinicalDocumentation": {
                "Sections": [
                    {
                        "SectionName": "ASSESSMENT",
                        "Summary": [
                            {
                                "SummarizedSegment": "Unit assessment α 🧪.",
                                "EvidenceLinks": [{"SegmentId": "unit-1"}],
                            }
                        ],
                    }
                ]
            }
        },
    )


def test_exact_unicode_spans_and_original_hypotheses_are_retained() -> None:
    transcript, clinical = documents()
    before = copy.deepcopy((transcript, clinical))
    result = normalize_healthscribe(transcript, clinical)
    assert (transcript, clinical) == before
    assert result.offset_unit == "unicode_codepoint"
    assert result.turns[0].start_ms == 126
    assert result.turns[0].speaker_role == "PATIENT"
    assert len(result.words) == 1
    word = result.words[0]
    assert word.source_turn_id == "unit-1" and word.confidence == 0.91
    assert [(item.text, item.confidence) for item in word.alternatives] == [
        ("Unit", 0.91),
        ("Units", 0.08),
    ]
    evidence = result.evidence[0]
    assert (
        result.note_text[evidence.char_start : evidence.char_end]
        == "Unit assessment α 🧪."
    )
    assert evidence.references_resolved
    assert result.note_sha256 == hashlib.sha256(result.note_text.encode()).hexdigest()
    assert result.sections[-1].char_end == len(result.note_text)


def test_provider_trailing_newlines_do_not_break_spans() -> None:
    transcript, clinical = documents()
    clinical["ClinicalDocumentation"]["Sections"][0]["Summary"][0][
        "SummarizedSegment"
    ] += "\n\n"
    result = normalize_healthscribe(transcript, clinical)
    link = result.evidence[0]
    assert link.char_end == len(result.note_text)
    assert result.note_text[link.char_start : link.char_end].endswith("\n\n")


@pytest.mark.parametrize("fault", ["note_hash", "span", "word_link", "false_reference"])
def test_deserialized_storage_contract_rejects_tampering(fault: str) -> None:
    transcript, clinical = documents()
    value = normalize_healthscribe(transcript, clinical).model_dump()
    if fault == "note_hash":
        value["note_text"] += " changed"
    elif fault == "span":
        value["evidence"][0]["char_end"] = len(value["note_text"]) + 1
    elif fault == "word_link":
        value["words"][0]["source_turn_id"] = "absent"
    else:
        value["evidence"][0]["source_segment_ids"] = ["absent"]
    with pytest.raises(ValidationError):
        NormalizedScribe.model_validate(value)


def test_missing_or_dangling_links_are_preserved_as_unresolved() -> None:
    transcript, clinical = documents()
    summary = clinical["ClinicalDocumentation"]["Sections"][0]["Summary"][0]
    summary["EvidenceLinks"] = [{"SegmentId": "missing"}]
    result = normalize_healthscribe(transcript, clinical)
    assert result.evidence[0].source_segment_ids == ["missing"]
    assert not result.evidence[0].references_resolved
    summary["EvidenceLinks"] = []
    assert (
        not normalize_healthscribe(transcript, clinical).evidence[0].references_resolved
    )


def test_normalization_observability_contains_no_provider_text_or_validation_errors() -> (
    None
):
    transcript, clinical = documents()
    transcript["Conversation"]["TranscriptSegments"][0]["Content"] = (
        "unit-private-marker"
    )
    clinical["ClinicalDocumentation"]["Sections"][0]["Summary"][0][
        "SummarizedSegment"
    ] = "unit-private-marker"
    with capture_logs() as records:
        normalize_healthscribe(transcript, clinical)
        transcript["Conversation"]["TranscriptItems"][0]["EndAudioTime"] = -1
        with pytest.raises(ValidationError):
            normalize_healthscribe(transcript, clinical)
    assert [row["outcome"] for row in records] == ["NORMALIZED", "UNVERIFIED"]
    assert "unit-private-marker" not in str(records)
    assert all(row["Normalizations"] == 1 and "_aws" in row for row in records)


def test_overlapping_speakers_do_not_assign_a_word_arbitrarily() -> None:
    transcript, clinical = documents()
    second = copy.deepcopy(transcript["Conversation"]["TranscriptSegments"][0])
    second["SegmentId"] = "unit-2"
    second["ParticipantDetails"]["ParticipantRole"] = "CLINICIAN_0"
    transcript["Conversation"]["TranscriptSegments"].append(second)
    assert normalize_healthscribe(transcript, clinical).words[0].source_turn_id is None


@pytest.mark.parametrize(
    "role", [None, "speaker_0", "CLINICIAN_", "PATIENT_bad", "ADMIN", "patient"]
)
def test_unknown_speaker_roles_remain_unknown(role: str | None) -> None:
    assert participant_role(role) == "UNKNOWN"


@pytest.mark.parametrize("confidence", [float("nan"), float("inf"), -0.1, 1.1, True])
def test_invalid_confidence_cannot_become_trusted_evidence(confidence: Any) -> None:
    transcript, clinical = documents()
    transcript["Conversation"]["TranscriptItems"][0]["Alternatives"][0][
        "Confidence"
    ] = confidence
    with pytest.raises(ValidationError):
        normalize_healthscribe(transcript, clinical)


@pytest.mark.parametrize(
    "fault",
    [
        "duplicate",
        "reversed_turn",
        "missing_word_time",
        "no_words",
        "no_note",
        "excessive_overlap",
    ],
)
def test_incomplete_or_inconsistent_output_fails_closed(fault: str) -> None:
    transcript, clinical = documents()
    conversation = transcript["Conversation"]
    if fault == "duplicate":
        conversation["TranscriptSegments"] *= 2
    elif fault == "reversed_turn":
        conversation["TranscriptSegments"][0]["EndAudioTime"] = 0.1
    elif fault == "missing_word_time":
        del conversation["TranscriptItems"][0]["EndAudioTime"]
    elif fault == "no_words":
        conversation["TranscriptItems"] = conversation["TranscriptItems"][1:]
    elif fault == "no_note":
        clinical["ClinicalDocumentation"]["Sections"][0]["Summary"] = []
    else:
        source = conversation["TranscriptSegments"][0]
        conversation["TranscriptSegments"] = [
            {**source, "SegmentId": "unit-" + str(i)} for i in range(33)
        ]
    with pytest.raises((ValueError, ValidationError)):
        normalize_healthscribe(transcript, clinical)
