import {
  ArnFormat,
  CfnElement,
  CfnOutput,
  Duration,
  RemovalPolicy,
  Stack,
  StackProps,
  Tags,
  Validations,
} from "aws-cdk-lib";
import {
  AnyPrincipal,
  Effect,
  PolicyStatement,
  Role,
  ServicePrincipal,
} from "aws-cdk-lib/aws-iam";
import { Key } from "aws-cdk-lib/aws-kms";
import {
  BlockPublicAccess,
  CfnBucket,
  Bucket,
  BucketEncryption,
  ObjectOwnership,
  StorageClass,
} from "aws-cdk-lib/aws-s3";
import { Construct } from "constructs";

export interface IngestionAssetsProps extends StackProps {
  stage: string;
  tenant: string;
  tenantId: string;
  keyArn: string;
}

/** Persistent encrypted source evidence; no public trigger or fabricated records. */
export class CellIngestionAssets extends Stack {
  public readonly evidenceBucket: Bucket;
  public readonly scribeRole: Role;
  constructor(scope: Construct, id: string, props: IngestionAssetsProps) {
    super(scope, id, props);
    if (props.stage !== "dev" || props.tenant !== "a")
      throw new Error(
        "This initial ingestion slice supports only the authorized dev cell",
      );
    if (
      !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(
        props.tenantId,
      )
    )
      throw new Error("An explicit cell tenant UUID is required");
    if (
      !/^arn:aws:kms:[a-z0-9-]+:[0-9]{12}:key\/[0-9a-f-]{36}$/.test(
        props.keyArn,
      )
    )
      throw new Error("The existing cell data encryption key is required");
    if (
      !props.env?.account ||
      !props.env?.region ||
      !props.keyArn.startsWith(
        `arn:aws:kms:${props.env.region}:${props.env.account}:key/`,
      )
    )
      throw new Error(
        "The encryption key must belong to this explicit cell account and region",
      );
    for (const [name, value] of Object.entries({
      Project: "verimed",
      Env: props.stage,
      Tenant: props.tenant,
    }))
      Tags.of(this).add(name, value);
    this.node.setContext(
      "@aws-cdk/aws-s3:serverAccessLogsUseBucketPolicy",
      true,
    );
    const key = Key.fromKeyArn(this, "CellKey", props.keyArn);
    const logs = new Bucket(this, "AccessLogs", {
      encryption: BucketEncryption.S3_MANAGED,
      blockPublicAccess: BlockPublicAccess.BLOCK_ALL,
      enforceSSL: true,
      objectOwnership: ObjectOwnership.BUCKET_OWNER_ENFORCED,
      removalPolicy: RemovalPolicy.RETAIN,
    });
    Validations.of(logs).acknowledge({
      id: "AwsSolutions::AwsSolutions-S1",
      reason:
        "This is the S3 access-log destination; recursive self-logging is not enabled.",
    });
    const bucket = new Bucket(this, "Evidence", {
      encryption: BucketEncryption.KMS,
      encryptionKey: key,
      bucketKeyEnabled: true,
      versioned: true,
      blockPublicAccess: BlockPublicAccess.BLOCK_ALL,
      enforceSSL: true,
      objectOwnership: ObjectOwnership.BUCKET_OWNER_ENFORCED,
      removalPolicy: RemovalPolicy.RETAIN,
      serverAccessLogsBucket: logs,
      serverAccessLogsPrefix: "evidence/",
      lifecycleRules: [
        {
          abortIncompleteMultipartUploadAfter: Duration.days(1),
          expiration: Duration.days(2557),
          noncurrentVersionExpiration: Duration.days(2557),
          transitions: [
            {
              storageClass: StorageClass.GLACIER_INSTANT_RETRIEVAL,
              transitionAfter: Duration.days(90),
            },
          ],
        },
      ],
    });
    this.evidenceBucket = bucket;
    // HealthScribe validates writes using service-chosen keys. Isolate those
    // writes in a dedicated tenant output bucket instead of widening access
    // to the source bucket's input/generation namespaces.
    const output = new Bucket(this, "ScribeOutputs", {
      encryption: BucketEncryption.KMS,
      encryptionKey: key,
      bucketKeyEnabled: true,
      versioned: true,
      blockPublicAccess: BlockPublicAccess.BLOCK_ALL,
      enforceSSL: true,
      objectOwnership: ObjectOwnership.BUCKET_OWNER_ENFORCED,
      removalPolicy: RemovalPolicy.RETAIN,
      serverAccessLogsBucket: logs,
      serverAccessLogsPrefix: "scribe-outputs/",
      lifecycleRules: [
        {
          expiration: Duration.days(2557),
          noncurrentVersionExpiration: Duration.days(2557),
        },
      ],
    });
    (output.node.defaultChild as CfnBucket).notificationConfiguration = {
      eventBridgeConfiguration: { eventBridgeEnabled: true },
    };
    const inputPrefix = `input/${props.tenantId}/*`;
    // Fail overwrite attempts at the storage boundary, including multipart completion.
    bucket.addToResourcePolicy(
      new PolicyStatement({
        effect: Effect.DENY,
        principals: [new AnyPrincipal()],
        actions: ["s3:PutObject"],
        resources: [bucket.arnForObjects(inputPrefix)],
        conditions: {
          Null: { "s3:if-none-match": "true" },
          Bool: { "s3:ObjectCreationOperation": "true" },
        },
      }),
    );
    const serviceSourceArn = this.formatArn({
      service: "transcribe",
      resource: "*",
      arnFormat: ArnFormat.NO_RESOURCE_NAME,
    });
    const role = new Role(this, "ScribeDataAccess", {
      assumedBy: new ServicePrincipal("transcribe.amazonaws.com", {
        conditions: {
          StringEquals: { "aws:SourceAccount": this.account },
          ArnLike: { "aws:SourceArn": serviceSourceArn },
        },
      }),
    });
    this.scribeRole = role;
    role.addToPolicy(
      new PolicyStatement({
        actions: ["s3:GetBucketLocation"],
        resources: [bucket.bucketArn, output.bucketArn],
      }),
    );
    role.addToPolicy(
      new PolicyStatement({
        actions: ["s3:ListBucket"],
        resources: [bucket.bucketArn, output.bucketArn],
        // HeadBucket requires ListBucket without a prefix. Object data access
        // remains restricted to this tenant's input and job-output prefixes.
      }),
    );
    role.addToPolicy(
      new PolicyStatement({
        actions: ["s3:GetObject"],
        resources: [bucket.arnForObjects(inputPrefix)],
      }),
    );
    role.addToPolicy(
      new PolicyStatement({
        actions: ["s3:PutObject"],
        resources: [output.arnForObjects("*")],
      }),
    );
    role.addToPolicy(
      new PolicyStatement({
        actions: [
          "kms:Decrypt",
          "kms:Encrypt",
          "kms:GenerateDataKey",
          "kms:GenerateDataKeyWithoutPlaintext",
          "kms:DescribeKey",
        ],
        resources: [key.keyArn],
      }),
    );
    const bucketId = this.getLogicalId(bucket.node.defaultChild as CfnElement);
    for (const prefix of [inputPrefix])
      Validations.of(role).acknowledge({
        id: `AwsSolutions::AwsSolutions-IAM5[Resource::<${bucketId}.Arn>/${prefix}]`,
        reason:
          "Encounter and content hashes require wildcard paths inside this one tenant's evidence bucket/prefix; service trust is account and region scoped per HealthScribe documentation; object permissions remain tenant-prefix scoped.",
      });
    Validations.of(role).acknowledge({
      id: `AwsSolutions::AwsSolutions-IAM5[Resource::<${this.getLogicalId(output.node.defaultChild as CfnElement)}.Arn>/*]`,
      reason:
        "Service validation and job outputs use service-selected paths inside this one dedicated tenant output bucket; source evidence has no write grant.",
    });
    new CfnOutput(this, "Bucket", { value: bucket.bucketName });
    new CfnOutput(this, "OutputBucket", { value: output.bucketName });
    new CfnOutput(this, "KeyArn", { value: key.keyArn });
    new CfnOutput(this, "ScribeRoleArn", { value: role.roleArn });
    new CfnOutput(this, "TenantId", { value: props.tenantId });
  }
}
