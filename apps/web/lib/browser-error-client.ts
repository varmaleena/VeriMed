"use client";
import * as Sentry from "@sentry/nextjs";
import {
  browserDestination,
  browserErrorCodes,
  scrubBrowserEvent,
  type BrowserErrorCode,
  type BrowserErrorConfig,
} from "./browser-error-contract";

let configured = false;
const pending = new Set<BrowserErrorCode>();
const sent = new Map<BrowserErrorCode, number>();

export function reportBrowserError(code: BrowserErrorCode): void {
  if (!browserErrorCodes.includes(code)) return;
  if (!configured) {
    pending.add(code);
    return;
  }
  if (Date.now() - (sent.get(code) ?? 0) < 60000) return;
  sent.set(code, Date.now());
  try {
    Sentry.captureMessage(code, "error");
  } catch {
    /* Telemetry cannot replace clinical behavior. */
  }
}

export function initializeBrowserErrors(config: BrowserErrorConfig): void {
  if (
    configured ||
    !browserDestination(config.dsn) ||
    !/^[0-9a-f]{40}$/.test(config.release)
  )
    return;
  try {
    const client = Sentry.init({
      dsn: config.dsn,
      tunnel: "/api/error-reports",
      defaultIntegrations: false,
      integrations: [],
      dataCollection: {
        userInfo: false,
        cookies: false,
        httpHeaders: false,
        httpBodies: [],
        urlQueryParams: false,
        graphQL: { document: false, variables: false },
        genAI: { inputs: false, outputs: false },
        mcp: { inputs: false, outputs: false },
        databaseQueryData: false,
        queues: false,
        stackFrameVariables: false,
        frameContextLines: 0,
      },
      attachStacktrace: false,
      maxBreadcrumbs: 0,
      sendClientReports: false,
      tracesSampleRate: 0,
      replaysSessionSampleRate: 0,
      replaysOnErrorSampleRate: 0,
      profileSessionSampleRate: 0,
      transportOptions: { fetchOptions: { credentials: "same-origin" } },
      beforeBreadcrumb: () => null,
      beforeSendLog: () => null,
      beforeSendMetric: () => null,
      beforeSendTransaction: () => null,
      beforeSend: (event) => {
        const safe = scrubBrowserEvent(event);
        return safe ? { ...safe, release: config.release } : null;
      },
    });
    if (!client) return;
  } catch {
    return;
  }
  configured = true;
  for (const code of pending) reportBrowserError(code);
  pending.clear();
}
