import { CfnOutput, Stack, StackProps, Tags } from "aws-cdk-lib";
import {
  CfnApplicationInferenceProfile,
  CfnGuardrail,
  CfnGuardrailVersion,
} from "aws-cdk-lib/aws-bedrock";
import { Construct } from "constructs";

export interface GeneratorModelsProps extends StackProps {
  stage: string;
  tenant: string;
  sourceProfileArn: string;
}

/** Synthetic planner only; clinical audit models and the gateway arrive in Phase 3. */
export class CellGeneratorModels extends Stack {
  constructor(scope: Construct, id: string, props: GeneratorModelsProps) {
    super(scope, id, props);
    if (
      props.stage !== "dev" ||
      props.tenant !== "a" ||
      !props.env?.account ||
      !props.env?.region
    )
      throw new Error(
        "The initial generator requires an explicit dev cell account and region",
      );
    const prefix = `arn:aws:bedrock:${props.env.region}:${props.env.account}:inference-profile/`;
    if (
      !props.sourceProfileArn.startsWith(prefix) ||
      !/^[A-Za-z0-9:.\-]+$/.test(props.sourceProfileArn.slice(prefix.length))
    )
      throw new Error(
        "A catalog-verified source profile in this cell account/region is required",
      );
    for (const [name, value] of Object.entries({
      Project: "verimed",
      Tenant: props.tenant,
      Env: props.stage,
    }))
      Tags.of(this).add(name, value);
    const profile = new CfnApplicationInferenceProfile(this, "FastProfile", {
      inferenceProfileName: `chartvigil-${props.stage}-${props.tenant}-generator`,
      description: "Tenant synthetic encounter planner and dialogue generation",
      modelSource: { copyFrom: props.sourceProfileArn },
      tags: [{ key: "ModelAlias", value: "MODEL_FAST_ID" }],
    });
    const guardrail = new CfnGuardrail(this, "GeneratorGuardrail", {
      name: `chartvigil-${props.stage}-${props.tenant}-generator`,
      blockedInputMessaging: "GENERATOR_INPUT_BLOCKED",
      blockedOutputsMessaging: "GENERATOR_OUTPUT_BLOCKED",
      contentPolicyConfig: {
        filtersConfig: [
          {
            type: "PROMPT_ATTACK",
            inputStrength: "HIGH",
            outputStrength: "NONE",
          },
        ],
      },
      sensitiveInformationPolicyConfig: {
        piiEntitiesConfig: [
          { type: "NAME", action: "BLOCK" },
          { type: "EMAIL", action: "BLOCK" },
          { type: "PHONE", action: "BLOCK" },
          { type: "US_SOCIAL_SECURITY_NUMBER", action: "BLOCK" },
        ],
      },
      wordPolicyConfig: {
        wordsConfig: [{ text: "chartvigil-protected-input-canary" }],
      },
    });
    const version = new CfnGuardrailVersion(this, "GeneratorGuardrailVersion", {
      guardrailIdentifier: guardrail.attrGuardrailId,
      description:
        "Identifier filtering and untrusted input prompt-attack protection",
    });
    new CfnOutput(this, "FastModelArn", {
      value: profile.attrInferenceProfileArn,
    });
    new CfnOutput(this, "GuardrailId", { value: guardrail.attrGuardrailId });
    new CfnOutput(this, "GuardrailArn", { value: guardrail.attrGuardrailArn });
    new CfnOutput(this, "GuardrailVersion", { value: version.attrVersion });
  }
}
