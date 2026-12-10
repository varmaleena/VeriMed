"""Unit-only provider doubles; live service delivery is verified separately."""

import io
import wave
from typing import Any

import pytest
from pydantic import BaseModel, ConfigDict, ValidationError
from simulator.audio import AudioUnavailable, RenderConfig, render_dialogue
from simulator.context import minimize_context
from simulator.generation import Dialogue
from simulator.model_client import (
    GenerationUnavailable,
    ModelConfig,
    StructuredGenerator,
)
from structlog.testing import capture_logs


class UnitRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")
    value: int


def model_config() -> ModelConfig:
    return ModelConfig(
        model_id="arn:aws:bedrock:us-east-1:111111111111:application-inference-profile/unitprofile",
        guardrail_id="unitguardrail",
        guardrail_version="1",
    )


class Bedrock:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.guards = ["NONE", "NONE"]
        self.response: dict[str, Any] = {
            "stopReason": "tool_use",
            "output": {
                "message": {
                    "content": [
                        {"toolUse": {"name": "emit_record", "input": {"value": 7}}}
                    ]
                }
            },
            "usage": {"inputTokens": 10, "outputTokens": 20},
        }

    def apply_guardrail(self, **kwargs: Any) -> dict[str, str]:
        self.calls.append(kwargs)
        return {"action": self.guards.pop(0)}

    def converse(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        return self.response


def test_generation_is_profile_bound_structured_guarded_and_payload_free() -> None:
    provider = Bedrock()
    with capture_logs() as records:
        result = StructuredGenerator(provider, model_config()).generate(
            UnitRecord, "unit-private-prompt", UnitRecord(value=1)
        )
    assert (
        result.value.value == 7
        and result.input_tokens == 10
        and result.output_tokens == 20
    )
    assert len(result.prompt_sha256) == 64
    assert [call.get("source") for call in provider.calls] == ["INPUT", None, "OUTPUT"]
    assert provider.calls[1]["modelId"] == model_config().model_id
    assert provider.calls[1]["guardrailConfig"]["trace"] == "disabled"
    assert provider.calls[1]["toolConfig"]["toolChoice"] == {
        "tool": {"name": "emit_record"}
    }
    assert records[0]["outcome"] == "GENERATED"
    assert "unit-private-prompt" not in str(records)


@pytest.mark.parametrize(
    "fault",
    ["input_blocked", "output_blocked", "incomplete", "bad_schema", "usage_missing"],
)
def test_generation_never_returns_unchecked_or_incomplete_results(fault: str) -> None:
    provider = Bedrock()
    if fault == "input_blocked":
        provider.guards[0] = "GUARDRAIL_INTERVENED"
    elif fault == "output_blocked":
        provider.guards[1] = "GUARDRAIL_INTERVENED"
    elif fault == "incomplete":
        provider.response["stopReason"] = "max_tokens"
    elif fault == "bad_schema":
        provider.response["output"]["message"]["content"][0]["toolUse"]["input"] = {
            "wrong": "unit-private-marker"
        }
    else:
        provider.response["usage"] = {}
    with capture_logs() as records, pytest.raises(GenerationUnavailable) as error:
        StructuredGenerator(provider, model_config()).generate(
            UnitRecord, "version:unit", UnitRecord(value=1)
        )
    assert "unit-private-marker" not in str(error.value) + str(records)
    assert records[0]["outcome"] == "UNAVAILABLE"
    if fault == "input_blocked":
        assert len(provider.calls) == 1


def test_minimization_never_copies_direct_identifiers_or_narrative() -> None:
    patient = {
        "name": [{"text": "unit-private-name"}],
        "id": "unit-private-id",
        "birthDate": "1980-01-23",
        "gender": "female",
        "telecom": [{"value": "unit-private-contact"}],
        "address": [{"text": "unit-private-address"}],
        "text": {"div": "unit-private-narrative"},
    }
    context = minimize_context(
        patient,
        [
            {
                "code": {
                    "coding": [
                        {
                            "system": "http://snomed.info/sct",
                            "code": "123",
                            "display": "Unit clinical label",
                        }
                    ]
                },
                "note": [{"text": "unit-private-note"}],
            }
        ],
        [],
        [],
    )
    assert context.age_band == "adult" and len(context.conditions) == 1
    assert "unit-private" not in context.model_dump_json()
    assert "1980" not in context.model_dump_json()


def dialogue() -> Dialogue:
    return Dialogue.model_validate(
        {
            "turns": [
                {
                    "role": "CLINICIAN" if i % 2 == 0 else "PATIENT",
                    "text": "Unit synthetic speech.",
                }
                for i in range(6)
            ]
        }
    )


class Polly:
    def __init__(self) -> None:
        self.streams: list[io.BytesIO] = []
        self.calls: list[dict[str, Any]] = []
        self.body = b"\x01\x00" * 1600

    def synthesize_speech(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        stream = io.BytesIO(self.body)
        self.streams.append(stream)
        return {"AudioStream": stream, "RequestCharacters": len(kwargs["Text"])}


def test_polly_frames_channels_turns_and_billing_are_measured_from_actual_pcm() -> None:
    provider = Polly()
    result = render_dialogue(
        provider,
        dialogue(),
        RenderConfig(clinician_voice="unit-clinician", patient_voice="unit-patient"),
    )
    with wave.open(io.BytesIO(result.wav)) as audio:
        assert audio.getparams()[:3] == (2, 2, 16000)
        assert audio.getnframes() == 6 * 1600 + 5 * 4000
        assert audio.readframes(1) == b"\x01\x00\x00\x00"
        audio.setpos(5600)
        assert audio.readframes(1) == b"\x00\x00\x01\x00"
    assert result.turns[0].start_ms == 0 and result.turns[0].end_ms == 100
    assert result.turns[1].start_ms == 350
    assert result.billed_characters == sum(len(turn.text) for turn in dialogue().turns)
    assert all(stream.closed for stream in provider.streams)
    assert [call["VoiceId"] for call in provider.calls[:2]] == [
        "unit-clinician",
        "unit-patient",
    ]


@pytest.mark.parametrize("body", [b"", b"\x01", b"\x00" * (16000 * 600 * 2 + 2)])
def test_invalid_or_oversized_polly_output_is_closed(body: bytes) -> None:
    provider = Polly()
    provider.body = body
    with pytest.raises(AudioUnavailable):
        render_dialogue(
            provider,
            dialogue(),
            RenderConfig(
                clinician_voice="unit-clinician", patient_voice="unit-patient"
            ),
        )
    assert all(stream.closed for stream in provider.streams)


def test_unconfigured_models_and_one_speaker_conversations_are_rejected() -> None:
    with pytest.raises(ValidationError):
        ModelConfig(
            model_id="a-model-constant", guardrail_id="unit", guardrail_version="DRAFT"
        )
    with pytest.raises(ValidationError):
        Dialogue.model_validate({"turns": [{"role": "PATIENT", "text": "unit"}] * 6})
