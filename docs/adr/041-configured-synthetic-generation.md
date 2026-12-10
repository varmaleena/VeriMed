# ADR 041: Configured synthetic generation model

Status: Accepted

The runtime synthetic generator needs structured planning and dialogue before Phase 3.
Resolve a working Bedrock catalog profile at deployment and create a tagged application profile.
Use MODEL_FAST_ID configuration; no product model ID is hardcoded.
Converse uses an explicit tool schema, followed by strict Pydantic validation.
Apply Guardrails to both minimized input and structured output arguments.
Only coded, de-identified chart context enters the model.
The direct profile call is limited to synthetic generation in this Phase 2 slice.
The shared LiteLLM gateway and application-profile budget controls remain Phase 3 work.
Failure, refusal, invalid schema or guardrail intervention stops generation.
The live component probe records actual tokens and prompt hashes without content.
No clinical audit or automatic sign-off capability is implied by this generator.
Sources: AWS Converse, ApplyGuardrail and Nova tool-use API documentation.
