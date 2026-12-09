import {
  CfnOutput,
  RemovalPolicy,
  Stack,
  StackProps,
  Tags,
  Validations,
} from "aws-cdk-lib";
import { CfnSecret } from "aws-cdk-lib/aws-secretsmanager";
import { Construct } from "constructs";

export class CellWebErrorReporting extends Stack {
  constructor(
    scope: Construct,
    id: string,
    props: StackProps & { stage: string; tenant: string; keyArn: string },
  ) {
    super(scope, id, props);
    if (props.stage !== "dev")
      throw new Error(
        "Browser reporting destination setup is currently dev-only",
      );
    for (const [name, value] of Object.entries({
      Project: "verimed",
      Env: props.stage,
      Tenant: props.tenant,
    }))
      Tags.of(this).add(name, value);
    const secret = new CfnSecret(this, "Destination", {
      description:
        "ChartVigil browser categorical error ingestion destination; no vendor account token",
      kmsKeyId: props.keyArn,
    });
    secret.applyRemovalPolicy(RemovalPolicy.RETAIN);
    Validations.of(secret).acknowledge({
      id: "AwsSolutions::AwsSolutions-SMG4",
      reason:
        "The public ingestion DSN is configured through the authenticated operator command. No vendor account token is stored; rotate through explicit staged updates.",
    });
    new CfnOutput(this, "SecretArn", { value: secret.ref });
  }
}
