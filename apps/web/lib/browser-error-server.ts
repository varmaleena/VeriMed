import "server-only";
import {
  SecretsManagerClient,
  GetSecretValueCommand,
} from "@aws-sdk/client-secrets-manager";
import {
  browserDestination,
  type BrowserErrorConfig,
} from "./browser-error-contract";

const state = globalThis as typeof globalThis & {
  verimedBrowserErrors?: { attempted: number; config?: BrowserErrorConfig };
};

/** Load public ingestion configuration only; vendor account tokens never enter the app runtime. */
export async function browserErrorConfig(): Promise<
  BrowserErrorConfig | undefined
> {
  const secret = process.env.WEB_ERROR_REPORTING_SECRET_ARN;
  const release = process.env.WEB_RELEASE ?? "";
  const environment = process.env.VERIMED_ENV;
  if (
    !secret ||
    !/^[0-9a-f]{40}$/.test(release) ||
    !["dev", "demo", "prod"].includes(environment ?? "")
  )
    return undefined;
  const cached = state.verimedBrowserErrors;
  if (
    cached &&
    Date.now() - cached.attempted < (cached.config ? 300000 : 15000)
  )
    return cached.config;
  state.verimedBrowserErrors = { attempted: Date.now() };
  const sdk = new SecretsManagerClient({
    region: process.env.AWS_REGION,
    maxAttempts: 1,
  });
  try {
    const response = await sdk.send(
      new GetSecretValueCommand({ SecretId: secret }),
      { abortSignal: AbortSignal.timeout(2500) },
    );
    const destination = browserDestination(response.SecretString ?? "");
    if (!destination) throw new Error("INVALID_ERROR_DESTINATION");
    const config: BrowserErrorConfig = {
      dsn: destination.dsn,
      release,
      environment: environment as BrowserErrorConfig["environment"],
    };
    state.verimedBrowserErrors = { attempted: Date.now(), config };
    return config;
  } catch {
    console.error(
      JSON.stringify({
        event: "browser_error_configuration",
        outcome: "UNAVAILABLE",
      }),
    );
    return undefined;
  } finally {
    sdk.destroy();
  }
}
