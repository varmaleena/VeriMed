import {
  CfnOutput,
  Duration,
  Names,
  Stack,
  StackProps,
  Tags,
  Validations,
} from "aws-cdk-lib";
import {
  CfnUserPoolGroup,
  CfnUserPoolUICustomizationAttachment,
  Mfa,
  OAuthScope,
  UserPool,
  UserPoolClient,
  AccountRecovery,
} from "aws-cdk-lib/aws-cognito";
import { Construct } from "constructs";

interface CellIdentityProps extends StackProps {
  stage: string;
  tenant: string;
  demoWithoutMfa?: boolean;
  hostedOrigin?: string;
}

export class CellIdentity extends Stack {
  constructor(scope: Construct, id: string, props: CellIdentityProps) {
    super(scope, id, props);
    Tags.of(this).add("Project", "verimed");
    Tags.of(this).add("Tenant", props.tenant);
    Tags.of(this).add("Env", props.stage);
    if (props.demoWithoutMfa && !["dev", "demo"].includes(props.stage))
      throw new Error(
        "Password-only sign-in is limited to synthetic dev/demo environments",
      );
    if (props.hostedOrigin) {
      const origin = new URL(props.hostedOrigin);
      if (
        origin.protocol !== "https:" ||
        origin.origin !== props.hostedOrigin ||
        !origin.hostname.endsWith(".cloudfront.net")
      )
        throw new Error(
          "The hosted callback must be a fixed AWS-managed CloudFront HTTPS origin",
        );
    }
    const pool = new UserPool(this, "Users", {
      selfSignUpEnabled: false,
      signInAliases: { email: true },
      autoVerify: { email: true },
      accountRecovery: AccountRecovery.EMAIL_ONLY,
      mfa: props.demoWithoutMfa ? Mfa.OFF : Mfa.REQUIRED,
      mfaSecondFactor: props.demoWithoutMfa
        ? undefined
        : { sms: false, otp: true },
      passwordPolicy: {
        minLength: 14,
        requireLowercase: true,
        requireUppercase: true,
        requireDigits: true,
        requireSymbols: true,
      },
    });
    Validations.of(pool).acknowledge({
      id: "AwsSolutions::AwsSolutions-COG8",
      reason:
        "The dev slice uses the default feature plan. Plus-tier threat protection remains a production rollout decision.",
    });
    if (props.demoWithoutMfa) {
      Validations.of(pool).acknowledge({
        id: "AwsSolutions::AwsSolutions-COG2",
        reason:
          "The owner explicitly requested password-only sign-in for the synthetic-data demo. See ADR 007.",
      });
    }
    const client = new UserPoolClient(this, "WebClient", {
      userPool: pool,
      generateSecret: true,
      preventUserExistenceErrors: true,
      enableTokenRevocation: true,
      accessTokenValidity: Duration.minutes(15),
      idTokenValidity: Duration.minutes(15),
      oAuth: {
        flows: { authorizationCodeGrant: true },
        scopes: [OAuthScope.OPENID, OAuthScope.PROFILE],
        callbackUrls: [
          "http://localhost:3000/api/auth/callback/cognito",
          ...(props.hostedOrigin
            ? [`${props.hostedOrigin}/api/auth/callback/cognito`]
            : []),
        ],
        logoutUrls: [
          "http://localhost:3000/login",
          ...(props.hostedOrigin ? [`${props.hostedOrigin}/login`] : []),
        ],
      },
    });
    const domain = pool.addDomain("LoginDomain", {
      cognitoDomain: {
        domainPrefix: `verimed-dev-${this.account}-${Names.uniqueId(this).toLowerCase().slice(-8)}`,
      },
    });
    // Hosted UI classic supports only the documented customizable CSS selectors.
    // https://docs.aws.amazon.com/cognito/latest/developerguide/hosted-ui-classic-branding.html
    const branding = new CfnUserPoolUICustomizationAttachment(
      this,
      "LoginBranding",
      {
        userPoolId: pool.userPoolId,
        clientId: client.userPoolClientId,
        css: [
          ".background-customizable { background-color: #f5f4f1; }",
          ".banner-customizable { padding: 28px 0; background-color: #fdfcfa; }",
          ".label-customizable { color: #151514; font-weight: 500; }",
          ".legalText-customizable { color: #686761; font-size: 12px; }",
          ".submitButton-customizable { color: #ffffff; background-color: #151514; height: 44px; font-size: 14px; }",
          ".submitButton-customizable:hover { color: #ffffff; background-color: #363633; }",
          ".inputField-customizable { color: #151514; background-color: #fdfcfa; border: 1px solid #b5b2a9; border-radius: 8px; height: 44px; }",
          ".inputField-customizable:focus { border-color: #151514; outline: 2px solid #151514; }",
        ].join("\n"),
      },
    );
    branding.node.addDependency(domain);
    for (const role of [
      "PHYSICIAN",
      "PHARMACIST",
      "CODER",
      "AUDITOR",
      "TENANT_ADMIN",
    ]) {
      new CfnUserPoolGroup(this, role, {
        userPoolId: pool.userPoolId,
        groupName: role,
      });
    }
    new CfnOutput(this, "UserPoolId", { value: pool.userPoolId });
    new CfnOutput(this, "ClientId", { value: client.userPoolClientId });
    new CfnOutput(this, "Issuer", {
      value: `https://cognito-idp.${this.region}.${this.urlSuffix}/${pool.userPoolId}`,
    });
    new CfnOutput(this, "LoginDomainUrl", { value: domain.baseUrl() });
  }
}
