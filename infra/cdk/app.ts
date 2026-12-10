import { App, Validations } from "aws-cdk-lib";
import { AwsSolutionsChecks } from "cdk-nag";
import { CellIngestion, CellIngestionProps } from "./cell-ingestion";
import { CellIdentity } from "./cell-identity";
import { CellWorklist } from "./cell-worklist";
import { CellFhirDemo } from "./cell-fhir-demo";
import { CellFhirImport } from "./cell-fhir-import";
import { CellSynthea } from "./cell-synthea";
import { CellObservability } from "./cell-observability";
import { CellWeb, CellWebAssets } from "./cell-web";
import { CellWebErrorReporting } from "./cell-web-error-reporting";
import { CellIngestionAssets } from "./cell-ingestion-assets";
import { CellGeneratorModels } from "./cell-generator-models";
import { GitHubDeploy } from "./github-deploy";
import { Bucket } from "aws-cdk-lib/aws-s3";
import { Key } from "aws-cdk-lib/aws-kms";
import { CellLedger } from "./cell-ledger";
import { HubCKS } from "./hub-cks";
import { verifyHubTopology } from "./deployment-topology";
import { CellCksAccess } from "./cell-cks-access";
import { CksQuotaProbe } from "./cks-quotas";
import { CksCaller } from "./cks-ingress";
import { readFileSync } from "node:fs";
import { AgentCoreSpike } from "./agentcore-spike";
import { FhirSpike } from "./fhir-spike";
import { HealthScribeSpike } from "./healthscribe-spike";
import { LiteLlmSpike } from "./litellm-spike";
import { CellFoundation, HubFoundation } from "./foundation";

const app = new App();
const stage: string = app.node.tryGetContext("env") ?? "dev";
const tenant: string = app.node.tryGetContext("cell") ?? "a";
const region = process.env.AWS_REGION ?? "us-east-1";
if (app.node.tryGetContext("cellIngestion") === "true") {
  const path = process.env.VERIMED_INGESTION_CONFIG;
  if (!path)
    throw new Error("Verified ingestion deployment configuration is required");
  const config = JSON.parse(readFileSync(path, "utf-8")) as Omit<
    CellIngestionProps,
    "env"
  >;
  new CellIngestion(app, "CellIngestion", {
    ...config,
    env: { account: process.env.VERIMED_CELL_ACCOUNT, region },
  });
}
if (app.node.tryGetContext("cellGeneratorModels") === "true") {
  const sourceProfileArn = process.env.VERIMED_GENERATOR_SOURCE_PROFILE_ARN;
  if (!sourceProfileArn)
    throw new Error("A catalog-verified generator source profile is required");
  new CellGeneratorModels(app, "CellGeneratorModels", {
    stage,
    tenant,
    sourceProfileArn,
    env: { region, account: process.env.VERIMED_CELL_ACCOUNT },
  });
}
if (app.node.tryGetContext("cellIngestionAssets") === "true") {
  const keyArn = process.env.VERIMED_INGEST_KEY_ARN;
  const tenantId = process.env.VERIMED_TENANT_ID;
  if (!keyArn || !tenantId)
    throw new Error("Existing cell data key and tenant UUID are required");
  new CellIngestionAssets(app, "CellIngestionAssets", {
    stage,
    tenant,
    tenantId,
    keyArn,
    env: { region, account: process.env.VERIMED_CELL_ACCOUNT },
  });
}
if (app.node.tryGetContext("cellWebErrorReporting") === "true") {
  const keyArn = process.env.VERIMED_WEB_KEY_ARN;
  if (!keyArn)
    throw new Error("The existing web asset encryption key is required");
  new CellWebErrorReporting(app, "CellWebErrorReporting", {
    stage,
    tenant,
    keyArn,
    env: { region, account: process.env.VERIMED_CELL_ACCOUNT },
  });
}
if (app.node.tryGetContext("cksQuotaProbe") === "true") {
  if (stage !== "dev" || tenant !== "a" || !process.env.VERIMED_CELL_ACCOUNT)
    throw new Error("Quota probe requires the configured dev cell a account");
  new CksQuotaProbe(app, "CksQuotaProbe", {
    env: { region, account: process.env.VERIMED_CELL_ACCOUNT },
  });
}
if (app.node.tryGetContext("githubDeploy") === "true") {
  const repository = process.env.VERIMED_GITHUB_REPOSITORY;
  const ownerId = process.env.VERIMED_GITHUB_OWNER_ID;
  const repositoryId = process.env.VERIMED_GITHUB_REPOSITORY_ID;
  if (!repository || !ownerId || !repositoryId)
    throw new Error("VERIMED_GITHUB_REPOSITORY is required for OIDC trust");
  new GitHubDeploy(app, "GitHubDeploy", {
    repository,
    ownerId,
    repositoryId,
    qualifier: "hnb659fds",
    env: { region, account: process.env.VERIMED_CELL_ACCOUNT },
  });
}
if (app.node.tryGetContext("cellWebAssets") === "true") {
  new CellWebAssets(app, "CellWebAssets", {
    stage,
    tenant,
    env: { region, account: process.env.VERIMED_CELL_ACCOUNT },
  });
}
if (app.node.tryGetContext("cellWeb") === "true") {
  const required = (name: string): string => {
    const value = process.env[name];
    if (!value) throw new Error(`${name} is required for hosted web`);
    return value;
  };
  new CellWeb(app, "CellWeb", {
    stage,
    tenant,
    bucket: required("VERIMED_WEB_CODE_BUCKET"),
    objectKey: required("VERIMED_WEB_CODE_KEY"),
    objectVersion: required("VERIMED_WEB_CODE_VERSION"),
    keyArn: required("VERIMED_WEB_KEY_ARN"),
    authSecretArn: required("WEB_AUTH_SECRET_ARN"),
    userPoolId: required("COGNITO_USER_POOL_ID"),
    clientId: required("AUTH_COGNITO_ID"),
    issuer: required("AUTH_COGNITO_ISSUER"),
    loginOrigin: required("AUTH_COGNITO_LOGIN_ORIGIN"),
    apiUrl: required("CELL_API_URL"),
    publicOrigin: required("VERIMED_WEB_ORIGIN"),
    browserErrorSecretArn: process.env.WEB_ERROR_REPORTING_SECRET_ARN,
    release: process.env.VERIMED_WEB_RELEASE,
    env: { region, account: process.env.VERIMED_CELL_ACCOUNT },
  });
}
const observability =
  app.node.tryGetContext("cellObservability") === "true"
    ? new CellObservability(app, "CellObservability", {
        stage,
        tenant,
        env: { region, account: process.env.VERIMED_CELL_ACCOUNT },
      })
    : undefined;
new HubFoundation(app, "HubFoundation", {
  stage,
  tenant: "hub",
  env: { region, account: process.env.VERIMED_HUB_ACCOUNT },
});
const cellFoundation = new CellFoundation(app, "CellFoundation", {
  stage,
  tenant,
  env: { region, account: process.env.VERIMED_CELL_ACCOUNT },
});
if (app.node.tryGetContext("cellCksAccess") === "true") {
  const bundle = process.env.VERIMED_CKS_BUNDLE;
  if (!bundle) throw new Error("A verified CKS bundle is required");
  new CellCksAccess(app, "CellCksAccess", {
    stage,
    tenant,
    bundle,
    vpc: cellFoundation.vpc,
    apiId: process.env.VERIMED_CKS_API_ID,
    env: { region, account: process.env.VERIMED_CELL_ACCOUNT },
  });
}
if (app.node.tryGetContext("cellSynthea") === "true") {
  const bucketName = process.env.VERIMED_TRANSFER_BUCKET;
  const keyArn = process.env.VERIMED_TRANSFER_KEY_ARN;
  const s3PrefixListId = process.env.VERIMED_S3_PREFIX_LIST_ID;
  if (!bucketName || !keyArn || !s3PrefixListId)
    throw new Error(
      "Existing cell transfer bucket/key and regional S3 prefix list are required",
    );
  new CellSynthea(app, "CellSynthea", {
    stage,
    tenant,
    vpc: cellFoundation.vpc,
    endpointSecurityGroup: cellFoundation.endpointSecurityGroup,
    s3PrefixListId,
    transferBucket: Bucket.fromBucketName(
      cellFoundation,
      "SyntheaTransfer",
      bucketName,
    ),
    transferKey: Key.fromKeyArn(cellFoundation, "SyntheaTransferKey", keyArn),
    imageDigest: process.env.VERIMED_SYNTHEA_IMAGE_DIGEST,
    buildContext: process.env.VERIMED_SYNTHEA_BUILD_CONTEXT,
    env: { region, account: process.env.VERIMED_CELL_ACCOUNT },
  });
}
Validations.of(app).addPlugins(new AwsSolutionsChecks(app));
if (app.node.tryGetContext("cellLedger") === "true") {
  const workerEnabled = app.node.tryGetContext("cellLedgerWorker") === "true";
  const workerConfig = workerEnabled
    ? {
        bundle: process.env.VERIMED_API_BUNDLE!,
        tenantId: process.env.VERIMED_TENANT_ID!,
        clusterArn: process.env.DATABASE_CLUSTER_ARN!,
        readerSecretArn: process.env.DATABASE_RUNTIME_SECRET_ARN!,
        databaseKeyArn: process.env.DATABASE_KEY_ARN!,
      }
    : undefined;
  if (workerConfig && Object.values(workerConfig).some((value) => !value))
    throw new Error(
      "Complete ledger worker deployment configuration is required",
    );
  new CellLedger(app, "CellLedger", {
    stage,
    tenant,
    worker: workerConfig
      ? {
          ...workerConfig,
          reserveConcurrency:
            app.node.tryGetContext("ledgerUseUnreserved") !== "true",
        }
      : undefined,
    env: { region, account: process.env.VERIMED_CELL_ACCOUNT },
  });
}
if (app.node.tryGetContext("cellFhirDemo") === "true") {
  const expiresAt = process.env.VERIMED_FHIR_EXPIRES_AT;
  if (!expiresAt) throw new Error("Provide the approved FHIR demo expiry");
  new CellFhirDemo(app, "CellFhirDemo", {
    expiresAt,
    env: { region, account: process.env.VERIMED_CELL_ACCOUNT },
  });
}
if (app.node.tryGetContext("cellWorklist") === "true") {
  const bundle = process.env.VERIMED_API_BUNDLE;
  const issuer = process.env.AUTH_COGNITO_ISSUER;
  const clientId = process.env.AUTH_COGNITO_ID;
  const tenantId = process.env.VERIMED_TENANT_ID;
  if (!bundle || !issuer || !clientId || !tenantId)
    throw new Error("Worklist deployment configuration is required");
  const traceExport = app.node.tryGetContext("cellTracing") === "true";
  if (traceExport && !observability)
    throw new Error("cellTracing requires cellObservability IaC configuration");
  const worklist = new CellWorklist(app, "CellWorklist", {
    traceExport,
    errorReporting: app.node.tryGetContext("cellErrorReporting") === "true",
    release: process.env.SENTRY_RELEASE,
    fhirExpiresAt: process.env.VERIMED_FHIR_EXPIRES_AT,
    bundle,
    issuer,
    clientId,
    tenantId,
    fhir:
      process.env.FHIR_ENDPOINT &&
      process.env.FHIR_DATASTORE_ARN &&
      process.env.VERIMED_FHIR_EXPIRES_AT
        ? {
            endpoint: process.env.FHIR_ENDPOINT,
            arn: process.env.FHIR_DATASTORE_ARN,
            expiresAt: process.env.VERIMED_FHIR_EXPIRES_AT,
            keyArn:
              process.env.FHIR_KMS_KEY_ARN ??
              (() => {
                throw new Error(
                  "FHIR_KMS_KEY_ARN is required for encrypted FHIR reads",
                );
              })(),
          }
        : undefined,
    env: { region, account: process.env.VERIMED_CELL_ACCOUNT },
  });
  if (traceExport && observability) worklist.addStackDependency(observability);
}
if (app.node.tryGetContext("cellIdentity") === "true") {
  new CellIdentity(app, "CellIdentity", {
    stage,
    tenant,
    hostedOrigin: process.env.VERIMED_WEB_ORIGIN,
    demoWithoutMfa: app.node.tryGetContext("demoWithoutMfa") === "true",
    env: { region, account: process.env.VERIMED_CELL_ACCOUNT },
  });
}
if (app.node.tryGetContext("agentCoreSpike") === "true") {
  const bundle = process.env.VERIMED_AGENTCORE_BUNDLE;
  const profileId = process.env.MODEL_CHALLENGER_ID;
  const modelArns = process.env.VERIMED_SPIKE_MODEL_ARNS?.split(",");
  if (!bundle || !profileId || !modelArns?.length) {
    throw new Error(
      "Provide the temporary Runtime bundle and Bedrock inference profile configuration",
    );
  }
  new AgentCoreSpike(app, "AgentCoreSpike", {
    bundle,
    profileId,
    modelArns,
    env: { region, account: process.env.VERIMED_CELL_ACCOUNT },
  });
}
if (app.node.tryGetContext("fhirSpike") === "true") {
  new FhirSpike(app, "FhirSpike", {
    env: { region, account: process.env.VERIMED_CELL_ACCOUNT },
  });
}
if (app.node.tryGetContext("healthscribeSpike") === "true") {
  new HealthScribeSpike(app, "HealthScribeSpike", {
    env: { region, account: process.env.VERIMED_CELL_ACCOUNT },
  });
}
if (app.node.tryGetContext("liteLlmSpike") === "true") {
  new LiteLlmSpike(app, "LiteLlmSpike", {
    env: { region, account: process.env.VERIMED_CELL_ACCOUNT },
  });
}

if (app.node.tryGetContext("hubCks") === "true") {
  const bundle = process.env.VERIMED_CKS_BUNDLE;
  const hub = process.env.VERIMED_HUB_ACCOUNT;
  const cell = process.env.VERIMED_CELL_ACCOUNT;
  const config = process.env.VERIMED_CKS_CALLERS_FILE;
  const cacheMajorVersion = process.env.CKS_CACHE_MAJOR_VERSION;
  if (!bundle || !hub || !cell || !config || !cacheMajorVersion)
    throw new Error(
      "Hub/cell account IDs, CKS bundle and explicit callers file are required",
    );
  verifyHubTopology(
    stage,
    hub,
    cell,
    app.node.tryGetContext("singleAccountDev") === "true",
  );
  const callers = JSON.parse(readFileSync(config, "utf8")) as CksCaller[];
  new HubCKS(app, "HubCKS", {
    bundle,
    stage,
    cacheMajorVersion,
    callers,
    env: { region, account: hub },
  });
}

if (app.node.tryGetContext("cellFhirImport") === "true") {
  const datastoreArn = process.env.FHIR_DATASTORE_ARN;
  if (!datastoreArn)
    throw new Error(
      "FHIR_DATASTORE_ARN is required for the existing import destination",
    );
  new CellFhirImport(app, "CellFhirImport", {
    datastoreArn,
    stage,
    tenant,
    env: { region, account: process.env.VERIMED_CELL_ACCOUNT },
  });
}
