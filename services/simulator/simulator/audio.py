"""Polly neural speech to bounded stereo WAV with exact synthetic turn timings."""

import hashlib
import io
import random
import sys
import wave
from array import array
from dataclasses import dataclass
from typing import Any

from opentelemetry import trace
from pydantic import Field

from .generation import Dialogue, StrictModel

SAMPLE_RATE = 16000
MAX_FRAMES = SAMPLE_RATE * 600
tracer = trace.get_tracer("verimed.simulator.audio")


class AudioUnavailable(RuntimeError):
    def __init__(self) -> None:
        super().__init__("AUDIO_GENERATION_UNAVAILABLE")


class RenderConfig(StrictModel):
    clinician_voice: str = Field(min_length=1, max_length=80)
    patient_voice: str = Field(min_length=1, max_length=80)
    pause_ms: int = Field(default=250, ge=0, le=2000, strict=True)
    noise_dbfs: int | None = Field(default=None, ge=-60, le=-25, strict=True)
    noise_seed: int = Field(default=0, ge=0, strict=True)


class AudioTurn(StrictModel):
    index: int
    role: str
    start_ms: int
    end_ms: int


@dataclass(frozen=True)
class RenderedAudio:
    wav: bytes
    sha256: str
    duration_ms: int
    turns: list[AudioTurn]
    billed_characters: int
    sample_rate: int = SAMPLE_RATE
    channels: int = 2


def select_voices(client: Any) -> RenderConfig:
    voices: list[dict[str, Any]] = []
    token: str | None = None
    for _ in range(10):
        response = client.describe_voices(
            Engine="neural",
            LanguageCode="en-US",
            **({"NextToken": token} if token else {}),
        )
        voices.extend(
            voice
            for voice in response.get("Voices", [])
            if not voice.get("Origin")
            and voice.get("Status") in {None, "active", "ACTIVE"}
            and "neural" in voice.get("SupportedEngines", [])
        )
        token = response.get("NextToken")
        if not token:
            break
    if token:
        raise AudioUnavailable()
    first = next(
        (voice["Id"] for voice in voices if voice.get("Gender") == "Female"), None
    )
    second = next(
        (
            voice["Id"]
            for voice in voices
            if voice.get("Gender") == "Male" and voice["Id"] != first
        ),
        None,
    )
    if not first or not second:
        raise AudioUnavailable()
    return RenderConfig(clinician_voice=first, patient_voice=second)


def render_dialogue(
    client: Any, dialogue: Dialogue, config: RenderConfig
) -> RenderedAudio:
    if config.clinician_voice == config.patient_voice:
        raise AudioUnavailable()
    with tracer.start_as_current_span(
        "simulator.audio.render", record_exception=False, set_status_on_exception=False
    ):
        try:
            raw = io.BytesIO()
            turns: list[AudioTurn] = []
            frames = characters = 0
            noise = random.Random(config.noise_seed)
            deviation = (
                32767 * 10 ** (config.noise_dbfs / 20)
                if config.noise_dbfs is not None
                else 0
            )
            with wave.open(raw, "wb") as output:
                output.setparams((2, 2, SAMPLE_RATE, 0, "NONE", "not compressed"))
                for index, turn in enumerate(dialogue.turns):
                    response = client.synthesize_speech(
                        Engine="neural",
                        VoiceId=config.clinician_voice
                        if turn.role == "CLINICIAN"
                        else config.patient_voice,
                        Text=turn.text,
                        TextType="text",
                        OutputFormat="pcm",
                        SampleRate=str(SAMPLE_RATE),
                    )
                    stream = response.get("AudioStream")
                    if stream is None:
                        raise AudioUnavailable()
                    try:
                        pcm = stream.read(2 * MAX_FRAMES + 1)
                    finally:
                        stream.close()
                    if not isinstance(pcm, bytes) or not pcm or len(pcm) % 2:
                        raise AudioUnavailable()
                    mono = array("h")
                    mono.frombytes(pcm)
                    if sys.byteorder != "little":
                        mono.byteswap()
                    if frames + len(mono) > MAX_FRAMES:
                        raise AudioUnavailable()
                    start = frames * 1000 // SAMPLE_RATE
                    stereo = array("h", [0]) * (2 * len(mono))
                    channel = 0 if turn.role == "CLINICIAN" else 1
                    stereo[channel::2] = mono
                    if deviation:
                        for sample in range(len(stereo)):
                            stereo[sample] = max(
                                -32768,
                                min(
                                    32767,
                                    stereo[sample] + round(noise.gauss(0, deviation)),
                                ),
                            )
                    if sys.byteorder != "little":
                        stereo.byteswap()
                    output.writeframes(stereo.tobytes())
                    frames += len(mono)
                    turns.append(
                        AudioTurn(
                            index=index,
                            role=turn.role,
                            start_ms=start,
                            end_ms=frames * 1000 // SAMPLE_RATE,
                        )
                    )
                    billed = response.get("RequestCharacters")
                    if type(billed) is not int or billed < 0:
                        raise AudioUnavailable()
                    characters += billed
                    if index < len(dialogue.turns) - 1:
                        pause_frames = config.pause_ms * SAMPLE_RATE // 1000
                        if frames + pause_frames > MAX_FRAMES:
                            raise AudioUnavailable()
                        output.writeframes(bytes(pause_frames * 4))
                        frames += pause_frames
            result = raw.getvalue()
            return RenderedAudio(
                wav=result,
                sha256=hashlib.sha256(result).hexdigest(),
                duration_ms=frames * 1000 // SAMPLE_RATE,
                turns=turns,
                billed_characters=characters,
            )
        except Exception:  # noqa: BLE001 -- Never echo dialogue, SDK bodies or voice-provider error text.
            raise AudioUnavailable() from None
