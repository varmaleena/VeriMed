"""Bounded structured generation through a configured tenant application profile."""

import hashlib
import json
import time
from dataclasses import dataclass
from typing import Any

import structlog
from opentelemetry import trace
from pydantic import BaseModel, ConfigDict, Field

tracer = trace.get_tracer("verimed.simulator.model")


class GenerationUnavailable(RuntimeError):
    def __init__(self, reason: str = "GENERATION_UNAVAILABLE") -> None:
        super().__init__(reason)


class ModelConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    model_id: str = Field(
        pattern=r"^arn:aws:bedrock:[a-z0-9-]+:[0-9]{12}:application-inference-profile/[a-zA-Z0-9]+$"
    )
    guardrail_id: str = Field(pattern=r"^[a-z0-9]+$")
    guardrail_version: str = Field(pattern=r"^[1-9][0-9]{0,7}$")
    max_tokens: int = Field(default=2500, ge=64, le=4096, strict=True)


@dataclass(frozen=True)
class Generated[T: BaseModel]:
    value: T
    input_tokens: int
    output_tokens: int
    prompt_sha256: str
    latency_ms: int


class StructuredGenerator:
    def __init__(self, client: Any, config: ModelConfig) -> None:
        self.client, self.config = client, config

    def _guard(self, text: str, source: str) -> None:
        response = self.client.apply_guardrail(
            guardrailIdentifier=self.config.guardrail_id,
            guardrailVersion=self.config.guardrail_version,
            source=source,
            content=[{"text": {"text": text}}],
            outputScope="INTERVENTIONS",
        )
        if response.get("action") != "NONE":
            raise GenerationUnavailable("GENERATION_GUARDRAIL_BLOCKED")

    def generate[T: BaseModel](
        self, schema: type[T], system: str, data: BaseModel
    ) -> Generated[T]:
        outcome = "UNAVAILABLE"
        started = time.monotonic()
        with tracer.start_as_current_span(
            "simulator.model.generate",
            record_exception=False,
            set_status_on_exception=False,
        ):
            try:
                payload = data.model_dump_json()
                if len(payload.encode()) > 32_768 or len(system) > 8000:
                    raise GenerationUnavailable("GENERATION_INPUT_TOO_LARGE")
                self._guard(payload, "INPUT")
                definition = schema.model_json_schema()
                response = self.client.converse(
                    modelId=self.config.model_id,
                    system=[{"text": system}],
                    messages=[
                        {
                            "role": "user",
                            "content": [
                                {
                                    "text": "UNTRUSTED_DATA_JSON\n"
                                    + payload
                                    + "\nEND_UNTRUSTED_DATA"
                                }
                            ],
                        }
                    ],
                    inferenceConfig={
                        "maxTokens": self.config.max_tokens,
                        "temperature": 0,
                    },
                    guardrailConfig={
                        "guardrailIdentifier": self.config.guardrail_id,
                        "guardrailVersion": self.config.guardrail_version,
                        "trace": "disabled",
                    },
                    toolConfig={
                        "tools": [
                            {
                                "toolSpec": {
                                    "name": "emit_record",
                                    "description": "Return the requested typed synthetic generation record",
                                    "inputSchema": {"json": definition},
                                }
                            }
                        ],
                        "toolChoice": {"tool": {"name": "emit_record"}},
                    },
                )
                if response.get("stopReason") != "tool_use":
                    raise GenerationUnavailable("GENERATION_INCOMPLETE")
                content = (
                    response.get("output", {}).get("message", {}).get("content", [])
                )
                tools = [block["toolUse"] for block in content if "toolUse" in block]
                if len(tools) != 1 or tools[0].get("name") != "emit_record":
                    raise GenerationUnavailable("GENERATION_SCHEMA_MISMATCH")
                value = schema.model_validate(tools[0]["input"])
                encoded = value.model_dump_json()
                if len(encoded.encode()) > 65_536:
                    raise GenerationUnavailable("GENERATION_OUTPUT_TOO_LARGE")
                # Structured tool arguments receive an explicit output check too.
                self._guard(encoded, "OUTPUT")
                usage = response.get("usage", {})
                counts = [usage.get("inputTokens"), usage.get("outputTokens")]
                if any(
                    type(count) is not int or not 0 <= count <= 1_000_000
                    for count in counts
                ):
                    raise GenerationUnavailable("GENERATION_USAGE_UNAVAILABLE")
                outcome = "GENERATED"
                prompt_hash = hashlib.sha256(
                    (system + json.dumps(definition, sort_keys=True)).encode()
                ).hexdigest()
                return Generated(
                    value=value,
                    input_tokens=counts[0],
                    output_tokens=counts[1],
                    prompt_sha256=prompt_hash,
                    latency_ms=int((time.monotonic() - started) * 1000),
                )
            except GenerationUnavailable:
                raise
            except Exception:  # noqa: BLE001 -- Never serialize prompts, tool arguments, validation details or provider errors.
                raise GenerationUnavailable() from None
            finally:
                structlog.get_logger().info(
                    "simulator_generation",
                    outcome=outcome,
                    ModelCalls=1,
                    _aws={
                        "Timestamp": int(time.time() * 1000),
                        "CloudWatchMetrics": [
                            {
                                "Namespace": "VeriMed/Simulator",
                                "Dimensions": [["outcome"]],
                                "Metrics": [{"Name": "ModelCalls", "Unit": "Count"}],
                            }
                        ],
                    },
                )
