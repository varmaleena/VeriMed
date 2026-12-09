import {
  ArnFormat,
  CfnOutput,
  Duration,
  Fn,
  RemovalPolicy,
  Stack,
  StackProps,
  Tags,
  Validations,
} from "aws-cdk-lib";
import {
  InterfaceVpcEndpoint,
  InterfaceVpcEndpointAwsService,
  IVpc,
  Port,
  SecurityGroup,
  SubnetType,
} from "aws-cdk-lib/aws-ec2";
import {
  AnyPrincipal,
  ArnPrincipal,
  Effect,
  PolicyStatement,
  Role,
  ServicePrincipal,
} from "aws-cdk-lib/aws-iam";
import { Key } from "aws-cdk-lib/aws-kms";
import { Architecture, Code, Function, Runtime } from "aws-cdk-lib/aws-lambda";
import { LogGroup, RetentionDays } from "aws-cdk-lib/aws-logs";
import { Construct } from "constructs";
import { lambdaVpcPolicy } from "./lambda-vpc-policy";

export interface CellCksAccessProps extends StackProps {
  stage: string;
  tenant: string;
  vpc: IVpc;
  bundle: string;
  apiId?: string;
}

/** Isolated cell-side service probes. Bootstrap denies all traffic until an API is bound. */
export class CellCksAccess extends Stack {
  constructor(scope: Construct, id: string, props: CellCksAccessProps) {
    super(scope, id, props);
    if (props.stage !== "dev")
      throw new Error("The diagnostic access stack is dev-only");
    if (props.apiId && !/^[a-z0-9]{10}$/.test(props.apiId))
      throw new Error("An actual REST API ID is required");
    Tags.of(this).add("Project", "verimed");
    Tags.of(this).add("Tenant", props.tenant);
    Tags.of(this).add("Env", props.stage);
    const key = new Key(this, "LogKey", { enableKeyRotation: true });
    key.addToResourcePolicy(
      new PolicyStatement({
        principals: [
          new ServicePrincipal(`logs.${this.region}.${this.urlSuffix}`),
        ],
        actions: [
          "kms:Encrypt",
          "kms:Decrypt",
          "kms:ReEncrypt*",
          "kms:GenerateDataKey*",
          "kms:DescribeKey",
        ],
        resources: ["*"],
        conditions: {
          ArnLike: {
            "kms:EncryptionContext:aws:logs:arn": this.formatArn({
              service: "logs",
              resource: "log-group",
              resourceName: "*",
              arnFormat: ArnFormat.COLON_RESOURCE_NAME,
            }),
          },
        },
      }),
    );
    const callerSg = new SecurityGroup(this, "CallerSecurityGroup", {
      vpc: props.vpc,
      allowAllOutbound: false,
    });
    const endpointSg = new SecurityGroup(this, "EndpointSecurityGroup", {
      vpc: props.vpc,
      allowAllOutbound: false,
    });
    endpointSg.addIngressRule(callerSg, Port.tcp(443));
    callerSg.addEgressRule(endpointSg, Port.tcp(443));
    const permitted = new Role(this, "CallerRole", {
      assumedBy: new ServicePrincipal("lambda.amazonaws.com"),
      inlinePolicies: { VpcAttachment: lambdaVpcPolicy() },
    });
    const denied = new Role(this, "DeniedRole", {
      assumedBy: new ServicePrincipal("lambda.amazonaws.com"),
      inlinePolicies: { VpcAttachment: lambdaVpcPolicy() },
    });
    Validations.of(permitted.node.defaultChild!).acknowledge({
      id: "AwsSolutions::AwsSolutions-IAM5[Resource::*]",
      reason:
        "AWS Lambda requires Resource:* for the six Hyperplane ENI operations (configuration-vpc documentation); this inline policy grants only those network lifecycle actions.",
    });
    Validations.of(denied.node.defaultChild!).acknowledge({
      id: "AwsSolutions::AwsSolutions-IAM5[Resource::*]",
      reason:
        "AWS Lambda requires Resource:* for the six Hyperplane ENI operations (configuration-vpc documentation); this inline policy grants only those network lifecycle actions.",
    });
    const endpoint = new InterfaceVpcEndpoint(this, "PrivateApiEndpoint", {
      vpc: props.vpc,
      service: InterfaceVpcEndpointAwsService.APIGATEWAY,
      privateDnsEnabled: false,
      open: false,
      securityGroups: [endpointSg],
      subnets: { subnets: [props.vpc.isolatedSubnets[0]] },
    });
    const resources = props.apiId
      ? ["normalize", "classes", "labels"].map((operation) =>
          this.formatArn({
            service: "execute-api",
            resource: props.apiId!,
            resourceName: `${props.stage}/POST/${operation}`,
          }),
        )
      : [];
    if (resources.length) {
      endpoint.addToPolicy(
        new PolicyStatement({
          principals: [new ArnPrincipal(permitted.roleArn)],
          actions: ["execute-api:Invoke"],
          resources,
        }),
      );
      permitted.addToPolicy(
        new PolicyStatement({
          actions: ["execute-api:Invoke"],
          resources,
          conditions: {
            StringEquals: { "aws:SourceVpce": endpoint.vpcEndpointId },
          },
        }),
      );
    } else {
      endpoint.addToPolicy(
        new PolicyStatement({
          effect: Effect.DENY,
          principals: [new AnyPrincipal()],
          actions: ["execute-api:Invoke"],
          resources: ["*"],
        }),
      );
    }
    const host = Fn.select(
      1,
      Fn.split(":", Fn.select(0, endpoint.vpcEndpointDnsEntries)),
    );
    for (const [name, role] of [
      ["Authorized", permitted],
      ["Denied", denied],
    ] as const) {
      const log = new LogGroup(this, `${name}Logs`, {
        encryptionKey: key,
        retention: RetentionDays.ONE_MONTH,
        removalPolicy: RemovalPolicy.RETAIN,
      });
      log.grantWrite(role);
      const probe = new Function(this, `${name}Probe`, {
        runtime: Runtime.PYTHON_3_12,
        architecture: Architecture.X86_64,
        handler: "cks.private_probe.handler",
        code: Code.fromAsset(props.bundle),
        role,
        logGroup: log,
        timeout: Duration.seconds(30),
        memorySize: 256,
        vpc: props.vpc,
        vpcSubnets: { subnetType: SubnetType.PRIVATE_ISOLATED },
        securityGroups: [callerSg],
        environment: {
          CKS_PRIVATE_HOST: host,
          CKS_STAGE: props.stage,
          ...(props.apiId ? { CKS_API_ID: props.apiId } : {}),
        },
      });
      Validations.of(probe).acknowledge({
        id: "AwsSolutions::AwsSolutions-L1",
        reason:
          "Python 3.12 is the pinned project runtime; these operator-only functions contain no clinical records.",
      });
      Validations.of(role).acknowledge({
        id: "AwsSolutions::AwsSolutions-IAM5",
        reason:
          "VPC ENI actions require dynamic resources and log writes use generated stream suffixes. The approved caller alone receives exact API method grants; the denial probe has none.",
      });
      new CfnOutput(this, `${name}Function`, { value: probe.functionName });
    }
    new CfnOutput(this, "CallerRoleArn", { value: permitted.roleArn });
    new CfnOutput(this, "EndpointId", { value: endpoint.vpcEndpointId });
    new CfnOutput(this, "EndpointHost", { value: host });
  }
}
