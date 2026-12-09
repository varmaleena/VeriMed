export const browserErrorCodes = [
  "BROWSER_RUNTIME_UNAVAILABLE",
  "APP_RENDER_UNAVAILABLE",
] as const;
export type BrowserErrorCode = (typeof browserErrorCodes)[number];
export interface BrowserErrorEvent {
  type: undefined;
  event_id: string;
  message: BrowserErrorCode;
  level: "error";
  platform: "javascript";
}
export interface BrowserErrorConfig {
  dsn: string;
  release: string;
  environment: "dev" | "demo" | "prod";
}

/** Never copy scope, exception, request, user or arbitrary event properties. */
export function scrubBrowserEvent(input: unknown): BrowserErrorEvent | null {
  if (!input || typeof input !== "object") return null;
  const event = input as Record<string, unknown>;
  if (
    typeof event.event_id !== "string" ||
    !/^[0-9a-f]{32}$/.test(event.event_id) ||
    !browserErrorCodes.some((code) => code === event.message)
  )
    return null;
  return {
    type: undefined,
    event_id: event.event_id,
    message: event.message as BrowserErrorCode,
    level: "error",
    platform: "javascript",
  };
}

/** Parse only one JSON event; attachments, sessions, traces and logs are rejected. */
export function browserEnvelopeCode(
  body: string,
  expectedRelease: string,
): BrowserErrorCode | null {
  if (new TextEncoder().encode(body).byteLength > 16384) return null;
  const lines = body.endsWith("\n")
    ? body.slice(0, -1).split("\n")
    : body.split("\n");
  if (lines.length !== 3) return null;
  try {
    const header: unknown = JSON.parse(lines[0]);
    const item: unknown = JSON.parse(lines[1]);
    const payload: unknown = JSON.parse(lines[2]);
    const event = scrubBrowserEvent(payload);
    if (
      !/^[0-9a-f]{40}$/.test(expectedRelease) ||
      !payload ||
      typeof payload !== "object" ||
      (payload as Record<string, unknown>).release !== expectedRelease
    )
      return null;
    if (
      !header ||
      typeof header !== "object" ||
      !item ||
      typeof item !== "object" ||
      (item as Record<string, unknown>).type !== "event" ||
      !event ||
      (header as Record<string, unknown>).event_id !== event.event_id
    )
      return null;
    return event.message;
  } catch {
    return null;
  }
}

export function browserDestination(
  dsn: string,
): { dsn: string; endpoint: string } | null {
  try {
    const value = new URL(dsn);
    if (
      value.protocol !== "https:" ||
      value.password ||
      value.port ||
      value.search ||
      value.hash ||
      !/^[0-9a-f]{32}$/.test(value.username) ||
      !/^o[0-9]+\.ingest\.us\.sentry\.io$/.test(value.hostname) ||
      !/^\/[0-9]+$/.test(value.pathname)
    )
      return null;
    const project = value.pathname.slice(1);
    const endpoint = new URL(`/api/${project}/envelope/`, value.origin);
    endpoint.searchParams.set("sentry_key", value.username);
    endpoint.searchParams.set("sentry_version", "7");
    return { dsn: value.toString(), endpoint: endpoint.toString() };
  } catch {
    return null;
  }
}

export function canReportBrowserError(
  user: { roles: string[]; expiresAt: number } | undefined,
): boolean {
  return Boolean(
    user &&
    Number.isFinite(user.expiresAt) &&
    user.expiresAt > Date.now() / 1000 &&
    user.roles.some((role) =>
      ["PHYSICIAN", "PHARMACIST", "CODER", "AUDITOR", "TENANT_ADMIN"].includes(
        role,
      ),
    ),
  );
}

export function sameOriginBrowserReport(
  origin: string | null,
  site: string | null,
  configured: string | undefined,
): boolean {
  try {
    return Boolean(
      configured &&
      origin === new URL(configured).origin &&
      site === "same-origin",
    );
  } catch {
    return false;
  }
}

export function makeBrowserEnvelope(
  code: BrowserErrorCode,
  config: BrowserErrorConfig,
): { eventId: string; body: string } {
  if (
    !browserErrorCodes.includes(code) ||
    !/^[0-9a-f]{40}$/.test(config.release) ||
    !["dev", "demo", "prod"].includes(config.environment)
  )
    throw new Error("INVALID_ERROR_CONFIGURATION");
  const eventId = crypto.randomUUID().replaceAll("-", "");
  const event = {
    event_id: eventId,
    message: code,
    level: "error",
    platform: "javascript",
    environment: config.environment,
    release: config.release,
    timestamp: Date.now() / 1000,
  };
  return {
    eventId,
    body:
      [
        JSON.stringify({
          event_id: eventId,
          sent_at: new Date().toISOString(),
        }),
        JSON.stringify({ type: "event", content_type: "application/json" }),
        JSON.stringify(event),
      ].join("\n") + "\n",
  };
}
