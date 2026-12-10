"""Normalize documented HealthScribe JSON while retaining original evidence IDs."""

import hashlib
import heapq
import re
import time
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Any, Literal

import structlog
from opentelemetry import trace
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

tracer = trace.get_tracer("verimed.ingestion")
Time = Annotated[float, Field(ge=0, le=86_400, allow_inf_nan=False, strict=True)]
ConfidenceValue = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False, strict=True)]
Identifier = Annotated[
    str, Field(min_length=1, max_length=160, pattern=r"^[A-Za-z0-9_.:-]+$")
]


def valid_text(value: str) -> str:
    value.encode("utf-8", errors="strict")
    if not value.strip():
        raise ValueError("EMPTY_SCRIBE_TEXT")
    return value


Text = Annotated[
    str, Field(min_length=1, max_length=32_768), AfterValidator(valid_text)
]


class ProviderModel(BaseModel):
    model_config = ConfigDict(extra="ignore")


class SourceAlternative(ProviderModel):
    Content: Text
    Confidence: ConfidenceValue | None = None


class SourceWord(ProviderModel):
    Type: Literal["PRONUNCIATION", "PUNCTUATION"]
    BeginAudioTime: Time | None = None
    EndAudioTime: Time | None = None
    Alternatives: list[SourceAlternative] = Field(min_length=1, max_length=20)


class Participant(ProviderModel):
    ParticipantRole: str = Field(max_length=80)


class SourceTurn(ProviderModel):
    SegmentId: Identifier
    BeginAudioTime: Time
    EndAudioTime: Time
    Content: Text
    ParticipantDetails: Participant | None = None


class ConversationBody(ProviderModel):
    TranscriptSegments: list[SourceTurn] = Field(min_length=1, max_length=10_000)
    TranscriptItems: list[SourceWord] = Field(min_length=1, max_length=100_000)


class TranscriptDocument(ProviderModel):
    Conversation: ConversationBody


class Evidence(ProviderModel):
    SegmentId: Identifier


class SummaryItem(ProviderModel):
    SummarizedSegment: Text
    EvidenceLinks: list[Evidence] = Field(default_factory=list, max_length=1000)


class Section(ProviderModel):
    SectionName: str = Field(min_length=1, max_length=100, pattern=r"^[A-Z_]+$")
    Summary: list[SummaryItem] = Field(max_length=1000)


class ClinicalBody(ProviderModel):
    Sections: list[Section] = Field(min_length=1, max_length=100)


class ClinicalDocument(ProviderModel):
    ClinicalDocumentation: ClinicalBody


class NormalizedModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Turn(NormalizedModel):
    source_id: str
    speaker_role: Literal["CLINICIAN", "PATIENT", "OTHER", "UNKNOWN"]
    start_ms: int = Field(ge=0)
    end_ms: int = Field(gt=0)
    text: str

    @model_validator(mode="after")
    def ordered(self) -> "Turn":
        if self.end_ms <= self.start_ms:
            raise ValueError("INVALID_TRANSCRIPT_TIMING")
        return self


class Alternative(NormalizedModel):
    text: str
    confidence: ConfidenceValue | None


class Word(NormalizedModel):
    source_turn_id: str | None
    start_ms: int
    end_ms: int
    text: str
    confidence: ConfidenceValue | None
    alternatives: list[Alternative]


class DraftEvidence(NormalizedModel):
    char_start: int
    char_end: int
    source_segment_ids: list[str]
    references_resolved: bool


class DraftSection(NormalizedModel):
    name: str
    char_start: int
    char_end: int


class NormalizedScribe(NormalizedModel):
    engine: Literal["healthscribe"] = "healthscribe"
    turns: list[Turn]
    words: list[Word]
    note_text: str
    note_sha256: str
    sections: list[DraftSection]
    evidence: list[DraftEvidence]
    offset_unit: Literal["unicode_codepoint"] = "unicode_codepoint"

    @model_validator(mode="after")
    def integrity(self) -> "NormalizedScribe":
        if (
            not self.note_text
            or len(self.note_text) > 1_000_000
            or hashlib.sha256(self.note_text.encode()).hexdigest() != self.note_sha256
        ):
            raise ValueError("INVALID_NORMALIZED_NOTE_INTEGRITY")
        turns = {turn.source_id: turn for turn in self.turns}
        if not turns or len(turns) != len(self.turns) or not self.words:
            raise ValueError("INVALID_NORMALIZED_TRANSCRIPT")
        for word in self.words:
            turn = turns.get(word.source_turn_id) if word.source_turn_id else None
            if not 0 <= word.start_ms < word.end_ms <= 86_400_000 or (
                word.source_turn_id is not None
                and (
                    turn is None
                    or not turn.start_ms <= word.start_ms < word.end_ms <= turn.end_ms
                )
            ):
                raise ValueError("INVALID_NORMALIZED_WORD_LINK")
        for section in self.sections:
            if not 0 <= section.char_start < section.char_end <= len(self.note_text):
                raise ValueError("INVALID_NORMALIZED_SECTION_SPAN")
        for link in self.evidence:
            if not 0 <= link.char_start < link.char_end <= len(self.note_text) or (
                link.references_resolved
                and (
                    not link.source_segment_ids
                    or any(source not in turns for source in link.source_segment_ids)
                )
            ):
                raise ValueError("INVALID_NORMALIZED_EVIDENCE_SPAN")
        return self


def milliseconds(value: float) -> int:
    return int((Decimal(str(value)) * 1000).to_integral_value(rounding=ROUND_HALF_UP))


def participant_role(
    value: str | None,
) -> Literal["CLINICIAN", "PATIENT", "OTHER", "UNKNOWN"]:
    if value is None:
        return "UNKNOWN"
    # Retain uncertainty; never infer a clinical role from turn order.
    if not re.fullmatch(r"(?:CLINICIAN|PATIENT|OTHER)(?:_[0-9]+)?", value):
        return "UNKNOWN"
    prefix = value.split("_", 1)[0]
    if prefix == "CLINICIAN":
        return "CLINICIAN"
    if prefix == "PATIENT":
        return "PATIENT"
    return "OTHER"


def assign_turns(turns: list[Turn], words: list[Word]) -> list[Word]:
    """Sweep intervals rather than scanning every turn for every word."""
    ordered = sorted(turns, key=lambda turn: turn.start_ms)
    active: dict[str, Turn] = {}
    ends: list[tuple[int, str]] = []
    cursor = 0
    result = list(words)
    for index, word in sorted(enumerate(words), key=lambda entry: entry[1].start_ms):
        while cursor < len(ordered) and ordered[cursor].start_ms <= word.start_ms:
            turn = ordered[cursor]
            active[turn.source_id] = turn
            heapq.heappush(ends, (turn.end_ms, turn.source_id))
            cursor += 1
        while ends and ends[0][0] <= word.start_ms:
            _, identifier = heapq.heappop(ends)
            active.pop(identifier, None)
        if len(active) > 32:
            raise ValueError("EXCESSIVE_TRANSCRIPT_OVERLAP")
        containing = [
            turn.source_id for turn in active.values() if word.end_ms <= turn.end_ms
        ]
        result[index] = word.model_copy(
            update={
                "source_turn_id": containing[0] if len(containing) == 1 else None,
            }
        )
    return result


def _normalize_healthscribe(
    transcript: dict[str, Any], clinical: dict[str, Any]
) -> NormalizedScribe:
    with tracer.start_as_current_span(
        "ingestion.scribe.normalize",
        record_exception=False,
        set_status_on_exception=False,
    ):
        conversation = TranscriptDocument.model_validate(transcript).Conversation
        documentation = ClinicalDocument.model_validate(clinical).ClinicalDocumentation
        turns = [
            Turn(
                source_id=source.SegmentId,
                speaker_role=participant_role(
                    source.ParticipantDetails.ParticipantRole
                    if source.ParticipantDetails
                    else None
                ),
                start_ms=milliseconds(source.BeginAudioTime),
                end_ms=milliseconds(source.EndAudioTime),
                text=source.Content,
            )
            for source in conversation.TranscriptSegments
        ]
        identifiers = {turn.source_id for turn in turns}
        if len(identifiers) != len(turns):
            raise ValueError("DUPLICATE_TRANSCRIPT_SEGMENT")
        words: list[Word] = []
        for item in conversation.TranscriptItems:
            if item.Type == "PUNCTUATION":
                continue
            if item.BeginAudioTime is None or item.EndAudioTime is None:
                raise ValueError("MISSING_WORD_TIMING")
            start, end = (
                milliseconds(item.BeginAudioTime),
                milliseconds(item.EndAudioTime),
            )
            if end <= start:
                raise ValueError("INVALID_WORD_TIMING")
            alternatives = [
                Alternative(text=value.Content, confidence=value.Confidence)
                for value in item.Alternatives
            ]
            words.append(
                Word(
                    source_turn_id=None,
                    start_ms=start,
                    end_ms=end,
                    text=alternatives[0].text,
                    confidence=alternatives[0].confidence,
                    alternatives=alternatives,
                )
            )
        if not words:
            raise ValueError("NO_TIMED_TRANSCRIPT_WORDS")
        chunks: list[str] = []
        sections: list[DraftSection] = []
        evidence: list[DraftEvidence] = []
        position = 0
        for section in documentation.Sections:
            if not section.Summary:
                continue
            section_start = position
            heading = section.SectionName.replace("_", " ").title() + "\n"
            chunks.append(heading)
            position += len(heading)
            for summary in section.Summary:
                text = summary.SummarizedSegment
                text.encode("utf-8", errors="strict")
                refs = list(
                    dict.fromkeys(value.SegmentId for value in summary.EvidenceLinks)
                )
                evidence.append(
                    DraftEvidence(
                        char_start=position,
                        char_end=position + len(text),
                        source_segment_ids=refs,
                        references_resolved=bool(refs)
                        and all(ref in identifiers for ref in refs),
                    )
                )
                chunks.append(text + "\n")
                position += len(text) + 1
            sections.append(
                DraftSection(
                    name=section.SectionName,
                    char_start=section_start,
                    char_end=position - 1,
                )
            )
            chunks.append("\n")
            position += 1
        # Remove only our final two separators, never the provider's own text.
        note = "".join(chunks)[:-2]
        if not note or len(note) > 1_000_000:
            raise ValueError("INVALID_DRAFT_SIZE")
        # All offsets address this exact canonical string, never reflowed HTML.
        return NormalizedScribe(
            turns=turns,
            words=assign_turns(turns, words),
            note_text=note,
            note_sha256=hashlib.sha256(note.encode("utf-8")).hexdigest(),
            sections=sections,
            evidence=evidence,
        )


def normalize_healthscribe(
    transcript: dict[str, Any], clinical: dict[str, Any]
) -> NormalizedScribe:
    outcome = "UNVERIFIED"
    try:
        result = _normalize_healthscribe(transcript, clinical)
        outcome = "NORMALIZED"
        return result
    finally:
        # Never log provider content, validation errors, note text or audio locations.
        structlog.get_logger().info(
            "scribe_normalization",
            outcome=outcome,
            Normalizations=1,
            _aws={
                "Timestamp": int(time.time() * 1000),
                "CloudWatchMetrics": [
                    {
                        "Namespace": "VeriMed/Ingestion",
                        "Dimensions": [["outcome"]],
                        "Metrics": [{"Name": "Normalizations", "Unit": "Count"}],
                    }
                ],
            },
        )
