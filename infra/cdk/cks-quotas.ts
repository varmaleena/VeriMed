import { CfnOutput, RemovalPolicy, Stack, StackProps, Tags } from "aws-cdk-lib";
import {
  AttributeType,
  BillingMode,
  Table,
  TableEncryption,
} from "aws-cdk-lib/aws-dynamodb";
import { IKey } from "aws-cdk-lib/aws-kms";
import { Construct } from "constructs";

export function providerQuotaTable(scope: Construct, key?: IKey): Table {
  return new Table(scope, "ProviderQuotas", {
    partitionKey: { name: "bucket", type: AttributeType.STRING },
    billingMode: BillingMode.PAY_PER_REQUEST,
    encryption: key
      ? TableEncryption.CUSTOMER_MANAGED
      : TableEncryption.AWS_MANAGED,
    encryptionKey: key,
    timeToLiveAttribute: "expires_at",
    pointInTimeRecoverySpecification: { pointInTimeRecoveryEnabled: true },
    removalPolicy: key ? RemovalPolicy.RETAIN : RemovalPolicy.DESTROY,
    deletionProtection: !!key,
  });
}

/** Temporary non-clinical concurrency probe; never hosts the hub service in a cell. */
export class CksQuotaProbe extends Stack {
  constructor(scope: Construct, id: string, props: StackProps) {
    super(scope, id, props);
    Tags.of(this).add("Project", "verimed");
    Tags.of(this).add("Env", "dev");
    Tags.of(this).add("Tenant", "a");
    Tags.of(this).add("Purpose", "quota-probe");
    const table = providerQuotaTable(this);
    new CfnOutput(this, "TableName", { value: table.tableName });
  }
}
