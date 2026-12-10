import {
  CfnOutput,
  Duration,
  RemovalPolicy,
  Stack,
  StackProps,
  Tags,
  Validations,
} from "aws-cdk-lib";
import { Construct } from "constructs";
import { Function, Runtime, Architecture, Code } from "aws-cdk-lib/aws-lambda";
import { PolicyStatement } from "aws-cdk-lib/aws-iam";
import { Key } from "aws-cdk-lib/aws-kms";
import { LogGroup, RetentionDays } from "aws-cdk-lib/aws-logs";
import { Secret } from "aws-cdk-lib/aws-secretsmanager";
import {
  AttributeType,
  BillingMode,
  Table,
  TableEncryption,
} from "aws-cdk-lib/aws-dynamodb";
import { Rule, RuleTargetInput, Schedule } from "aws-cdk-lib/aws-events";
import { LambdaFunction } from "aws-cdk-lib/aws-events-targets";
import {
  Chain,
  DefinitionBody,
  Fail,
  IntegrationPattern,
  JsonPath,
  LogLevel,
  StateMachine,
  TaskInput,
  Timeout,
} from "aws-cdk-lib/aws-stepfunctions";
import { LambdaInvoke } from "aws-cdk-lib/aws-stepfunctions-tasks";

export interface CellIngestionProps extends StackProps {
  devUnreservedConcurrency?: boolean;
  bundle: string;
  tenantId: string;
  clusterArn: string;
  keyArn: string;
  inputBucket: string;
  outputBucket: string;
  scribeRoleArn: string;
  modelArn: string;
  modelResourceArns: string[];
  guardrailArn: string;
  guardrailId: string;
  guardrailVersion: string;
  fhirEndpoint: string;
  fhirArn: string;
  fhirExpiresAt: string;
}

export class CellIngestion extends Stack {
  constructor(scope: Construct, id: string, props: CellIngestionProps) {
    super(scope, id, props);
    if (
      !props.env?.account ||
      !props.env?.region ||
      !/^[0-9a-f-]{36}$/.test(props.tenantId)
    )
      throw new Error(
        "An explicit cell account, region and tenant are required",
      );
    const prefix = `arn:aws:`;
    for (const arn of [
      props.clusterArn,
      props.keyArn,
      props.modelArn,
      props.guardrailArn,
      props.fhirArn,
    ]) {
      if (
        !arn.startsWith(prefix) ||
        arn.split(":")[4] !== props.env.account ||
        arn.split(":")[3] !== props.env.region
      )
        throw new Error(
          "Every runtime resource must belong to this cell account and region",
        );
    }
    if (
      !props.modelResourceArns.length ||
      props.modelResourceArns.some(
        (arn) =>
          !/^arn:aws:bedrock:(us-east-1|us-east-2|us-west-2):(:foundation-model\/|[0-9]{12}:inference-profile\/)/.test(
            arn,
          ),
      )
    )
      throw new Error("Catalog-resolved US model resources are required");
    for (const [name, value] of Object.entries({
      Project: "verimed",
      Tenant: "a",
      Env: "dev",
    }))
      Tags.of(this).add(name, value);
    const key = Key.fromKeyArn(this, "CellKey", props.keyArn);
    const workerSecret = new Secret(this, "WorkerCredentials", {
      encryptionKey: key,
      generateSecretString: {
        secretStringTemplate: JSON.stringify({
          username: "verimed_ingestion_worker",
        }),
        generateStringKey: "password",
        excludePunctuation: true,
        passwordLength: 40,
      },
    });
    const apiSecret = new Secret(this, "AdmissionCredentials", {
      encryptionKey: key,
      generateSecretString: {
        secretStringTemplate: JSON.stringify({
          username: "verimed_simulator_writer",
        }),
        generateStringKey: "password",
        excludePunctuation: true,
        passwordLength: 40,
      },
    });
    for (const secret of [workerSecret, apiSecret])
      Validations.of(secret).acknowledge({
        id: "AwsSolutions::AwsSolutions-SMG4",
        reason:
          "Generated development credentials have distinct least-privilege PostgreSQL roles; automated rotation remains a production operations gate.",
      });
    const callbacks = new Table(this, "Callbacks", {
      partitionKey: { name: "job", type: AttributeType.STRING },
      billingMode: BillingMode.PAY_PER_REQUEST,
      encryption: TableEncryption.CUSTOMER_MANAGED,
      encryptionKey: key,
      timeToLiveAttribute: "expires",
      pointInTimeRecoverySpecification: { pointInTimeRecoveryEnabled: true },
      removalPolicy: RemovalPolicy.RETAIN,
    });
    const logs = new LogGroup(this, "RuntimeLogs", {
      logGroupName: "CellWorklist-IngestionRuntime",
      encryptionKey: key,
      retention: RetentionDays.ONE_MONTH,
      removalPolicy: RemovalPolicy.RETAIN,
    });
    const worker = new Function(this, "Worker", {
      runtime: Runtime.PYTHON_3_12,
      architecture: Architecture.ARM_64,
      code: Code.fromAsset(props.bundle),
      handler: "simulator.worker.handler",
      memorySize: 512,
      timeout: Duration.minutes(15),
      reservedConcurrentExecutions: props.devUnreservedConcurrency
        ? undefined
        : 3,
      logGroup: logs,
      environment: {
        TENANT_ID: props.tenantId,
        CELL_ACCOUNT: props.env.account,
        INGESTION_BUCKET: props.inputBucket,
        SCRIBE_OUTPUT_BUCKET: props.outputBucket,
        INGESTION_KEY_ARN: props.keyArn,
        SCRIBE_ROLE_ARN: props.scribeRoleArn,
        DATABASE_CLUSTER_ARN: props.clusterArn,
        INGESTION_WORKER_SECRET_ARN: workerSecret.secretArn,
        MODEL_FAST_ID: props.modelArn,
        GUARDRAIL_ID: props.guardrailId,
        GUARDRAIL_VERSION: props.guardrailVersion,
        FHIR_ENDPOINT: props.fhirEndpoint,
        FHIR_EXPIRES_AT: props.fhirExpiresAt,
        CALLBACK_TABLE: callbacks.tableName,
        VERIMED_ENV: "dev",
      },
    });
    workerSecret.grantRead(worker);
    Validations.of(worker).acknowledge({
      id: "AwsSolutions::AwsSolutions-L1",
      reason:
        "Python 3.12 follows the pinned application runtime and Linux ARM wheel build.",
    });
    Validations.of(worker.role!).acknowledge({
      id: "AwsSolutions::AwsSolutions-IAM4[Policy::arn:<AWS::Partition>:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole]",
      reason:
        "The development function uses the AWS basic CloudWatch Logs delivery policy; clinical payloads and task tokens are never logged.",
    });
    worker.addToRolePolicy(
      new PolicyStatement({
        actions: [
          "kms:Encrypt",
          "kms:Decrypt",
          "kms:GenerateDataKey",
          "kms:GenerateDataKeyWithoutPlaintext",
          "kms:DescribeKey",
        ],
        resources: [props.keyArn],
      }),
    );
    const grant = (actions: string[], resources: string[]) =>
      worker.addToRolePolicy(new PolicyStatement({ actions, resources }));
    grant(
      [
        "rds-data:BeginTransaction",
        "rds-data:ExecuteStatement",
        "rds-data:CommitTransaction",
        "rds-data:RollbackTransaction",
      ],
      [props.clusterArn],
    );
    grant(
      ["s3:GetObject", "s3:GetObjectVersion", "s3:PutObject"],
      [
        `arn:aws:s3:::${props.inputBucket}/generation/${props.tenantId}/*`,
        `arn:aws:s3:::${props.inputBucket}/input/${props.tenantId}/*`,
        `arn:aws:s3:::${props.inputBucket}/normalized/${props.tenantId}/*`,
      ],
    );
    grant(
      ["s3:GetObject", "s3:GetObjectVersion"],
      [
        `arn:aws:s3:::${props.outputBucket}/vm-${props.tenantId.replaceAll("-", "")}-*/*`,
      ],
    );
    grant(
      ["bedrock:InvokeModel"],
      [props.modelArn, ...props.modelResourceArns],
    );
    grant(["bedrock:ApplyGuardrail"], [props.guardrailArn]);
    grant(
      ["healthlake:ReadResource", "healthlake:SearchWithGet"],
      [props.fhirArn],
    );
    grant(["polly:DescribeVoices", "polly:SynthesizeSpeech"], ["*"]);
    grant(
      ["transcribe:StartMedicalScribeJob", "transcribe:GetMedicalScribeJob"],
      [
        `arn:aws:transcribe:${props.env.region}:${props.env.account}:medical-scribe-job/vm-${props.tenantId.replaceAll("-", "")}-*`,
      ],
    );
    worker.addToRolePolicy(
      new PolicyStatement({
        actions: ["iam:PassRole"],
        resources: [props.scribeRoleArn],
        conditions: {
          StringEquals: { "iam:PassedToService": "transcribe.amazonaws.com" },
        },
      }),
    );
    grant(
      ["dynamodb:PutItem", "dynamodb:DeleteItem", "dynamodb:Scan"],
      [callbacks.tableArn],
    );
    grant(["states:SendTaskSuccess", "states:SendTaskFailure"], ["*"]);
    Validations.of(worker.role!).acknowledge({
      id: "AwsSolutions::AwsSolutions-IAM5[Resource::*]",
      reason:
        "Polly speech/catalog and Step Functions callback APIs do not support resource-level grants. Callback authority is additionally held in opaque tokens confined to the encrypted callback table; no StartExecution or arbitrary role passing is granted.",
    });
    for (const resource of [
      `arn:aws:s3:::${props.inputBucket}/generation/${props.tenantId}/*`,
      `arn:aws:s3:::${props.inputBucket}/input/${props.tenantId}/*`,
      `arn:aws:s3:::${props.inputBucket}/normalized/${props.tenantId}/*`,
      `arn:aws:s3:::${props.outputBucket}/vm-${props.tenantId.replaceAll("-", "")}-*/*`,
      `arn:aws:transcribe:${props.env.region}:${props.env.account}:medical-scribe-job/vm-${props.tenantId.replaceAll("-", "")}-*`,
    ])
      Validations.of(worker.role!).acknowledge({
        id: `AwsSolutions::AwsSolutions-IAM5[Resource::${resource}]`,
        reason:
          "Opaque encounter IDs and content hashes require wildcard paths limited to this one cell's tenant resources.",
      });
    const payload = (action: string) =>
      TaskInput.fromObject({
        action,
        tenant_id: JsonPath.stringAt("$.tenant_id"),
        run_id: JsonPath.stringAt("$.run_id"),
      });
    const failed = new LambdaInvoke(this, "MarkFailed", {
      lambdaFunction: worker,
      payload: payload("fail"),
      outputPath: "$.Payload",
    });
    failed.next(
      new Fail(this, "IngestionFailed", {
        error: "INGESTION_FAILED",
        cause:
          "The encounter could not be processed; review the categorical job status",
      }),
    );
    const generate = new LambdaInvoke(this, "GenerateEncounter", {
      lambdaFunction: worker,
      payload: payload("generate"),
      outputPath: "$.Payload",
    });
    const submit = new LambdaInvoke(this, "AwaitHealthScribe", {
      lambdaFunction: worker,
      integrationPattern: IntegrationPattern.WAIT_FOR_TASK_TOKEN,
      taskTimeout: Timeout.duration(Duration.minutes(30)),
      payload: TaskInput.fromObject({
        action: "submit",
        tenant_id: JsonPath.stringAt("$.tenant_id"),
        run_id: JsonPath.stringAt("$.run_id"),
        task_token: JsonPath.taskToken,
      }),
    });
    const normalize = new LambdaInvoke(this, "PersistEvidence", {
      lambdaFunction: worker,
      payload: payload("normalize"),
      outputPath: "$.Payload",
    });
    for (const task of [generate, submit, normalize])
      task.addCatch(failed, { resultPath: "$.failure" });
    const workflowLogs = new LogGroup(this, "WorkflowLogs", {
      logGroupName: "CellWorklist-IngestionWorkflow",
      encryptionKey: key,
      retention: RetentionDays.ONE_MONTH,
      removalPolicy: RemovalPolicy.RETAIN,
    });
    const machine = new StateMachine(this, "Workflow", {
      definitionBody: DefinitionBody.fromChainable(
        Chain.start(generate).next(submit).next(normalize),
      ),
      timeout: Duration.minutes(45),
      tracingEnabled: true,
      logs: {
        destination: workflowLogs,
        level: LogLevel.ERROR,
        includeExecutionData: false,
      },
    });
    Validations.of(machine).acknowledge({
      id: "AwsSolutions::AwsSolutions-SF1",
      reason:
        "Only errors are logged and execution payload logging is disabled so callback tokens cannot enter CloudWatch. Standard execution history and categorical worker metrics retain operational diagnosis.",
    });
    Validations.of(machine.role).acknowledge({
      id: `AwsSolutions::AwsSolutions-IAM5[Resource::<${this.getLogicalId(worker.node.defaultChild as import("aws-cdk-lib").CfnElement)}.Arn>:*]`,
      reason:
        "The workflow may invoke only this worker and its versions/aliases; CDK includes the qualified-function wildcard for optimized Lambda integration.",
    });
    // IAM requirements of X-Ray/log delivery are fixed service actions, not arbitrary data APIs.
    Validations.of(machine.role).acknowledge({
      id: "AwsSolutions::AwsSolutions-IAM5[Resource::*]",
      reason:
        "Step Functions X-Ray and CloudWatch Logs delivery actions require wildcard resources; execution payload logging is disabled.",
    });
    new Rule(this, "Reconcile", {
      schedule: Schedule.rate(Duration.minutes(1)),
      targets: [
        new LambdaFunction(worker, {
          event: RuleTargetInput.fromObject({ action: "reconcile" }),
          retryAttempts: 2,
        }),
      ],
    });
    new Rule(this, "OutputArrived", {
      eventPattern: {
        source: ["aws.s3"],
        detailType: ["Object Created"],
        detail: { bucket: { name: [props.outputBucket] } },
      },
      targets: [
        new LambdaFunction(worker, {
          event: RuleTargetInput.fromObject({ action: "reconcile" }),
          retryAttempts: 2,
        }),
      ],
    });
    new CfnOutput(this, "WorkflowArn", { value: machine.stateMachineArn });
    new CfnOutput(this, "WorkerSecretArn", { value: workerSecret.secretArn });
    new CfnOutput(this, "AdmissionSecretArn", { value: apiSecret.secretArn });
    new CfnOutput(this, "WorkerFunctionName", { value: worker.functionName });
    new CfnOutput(this, "CallbackTableName", { value: callbacks.tableName });
  }
}
