import { auth } from "../../../auth";
import { browserErrorConfig } from "../../../lib/browser-error-server";
import {
  browserDestination,
  browserEnvelopeCode,
  canReportBrowserError,
  makeBrowserEnvelope,
  sameOriginBrowserReport,
  type BrowserErrorCode,
} from "../../../lib/browser-error-contract";
import {
  startBrowserErrorReport,
  flushWebTracing,
} from "../../../lib/web-tracing";

export const runtime = "nodejs";

async function boundedBody(request: Request): Promise<string> {
  if (!request.body) throw new Error("EMPTY_ERROR_REPORT");
  const reader = request.body.getReader();
  const chunks: Uint8Array[] = [];
  let size = 0;
  const deadline = setTimeout(() => {
    void reader.cancel().catch(() => {});
  }, 1500);
  try {
    while (true) {
      const next = await reader.read();
      if (next.done) break;
      size += next.value.byteLength;
      if (size > 16384) {
        await reader.cancel();
        throw new Error("ERROR_REPORT_TOO_LARGE");
      }
      chunks.push(next.value);
    }
  } finally {
    clearTimeout(deadline);
    reader.releaseLock();
  }
  const body = new Uint8Array(size);
  let offset = 0;
  for (const chunk of chunks) {
    body.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return new TextDecoder("utf-8", { fatal: true }).decode(body);
}

export async function POST(request: Request): Promise<Response> {
  const span = startBrowserErrorReport(request.headers.get("traceparent"));
  let status = 503;
  let outcome = "UNAVAILABLE";
  function reply(value: number, code: string, eventId?: string): Response {
    status = value;
    outcome =
      value === 202 ? "DELIVERED" : value < 500 ? "REJECTED" : "UNAVAILABLE";
    return Response.json(
      { code, ...(eventId ? { eventId } : {}) },
      {
        status: value,
        headers: {
          "Cache-Control": "no-store",
          ...(value === 202 && eventId ? { "X-Error-Report-ID": eventId } : {}),
        },
      },
    );
  }
  try {
    const configuredOrigin = process.env.AUTH_URL;
    if (!configuredOrigin) return reply(503, "ERROR_REPORTING_UNAVAILABLE");
    if (
      !sameOriginBrowserReport(
        request.headers.get("origin"),
        request.headers.get("sec-fetch-site"),
        configuredOrigin,
      )
    )
      return reply(403, "ORIGIN_REJECTED");
    const session = await auth();
    if (!session?.user || session.user.expiresAt <= Date.now() / 1000)
      return reply(401, "AUTHENTICATION_REQUIRED");
    if (!canReportBrowserError(session.user))
      return reply(403, "ACCESS_DENIED");
    const config = await browserErrorConfig();
    const destination = config && browserDestination(config.dsn);
    if (!config || !destination)
      return reply(503, "ERROR_REPORTING_UNAVAILABLE");
    let code: BrowserErrorCode | null;
    try {
      code = browserEnvelopeCode(await boundedBody(request), config.release);
    } catch {
      return reply(400, "INVALID_ERROR_REPORT");
    }
    if (!code) return reply(400, "INVALID_ERROR_REPORT");
    // The client supplies no authoritative IDs, release, identity, URL or context.
    const { eventId, body: envelope } = makeBrowserEnvelope(code, config);
    const response = await fetch(destination.endpoint, {
      method: "POST",
      body: envelope,
      headers: { "Content-Type": "application/x-sentry-envelope" },
      credentials: "omit",
      redirect: "error",
      cache: "no-store",
      signal: AbortSignal.timeout(3500),
    });
    if (!response.ok) return reply(503, "ERROR_REPORTING_UNAVAILABLE");
    return reply(202, "ERROR_REPORT_ACCEPTED", eventId);
  } catch {
    return reply(503, "ERROR_REPORTING_UNAVAILABLE");
  } finally {
    span.setAttribute("http.response.status_code", status);
    if (status >= 500) span.setStatus({ code: 2 });
    span.end();
    console.log(
      JSON.stringify({
        event: "browser_error_report",
        outcome,
        BrowserErrorReports: 1,
        _aws: {
          Timestamp: Date.now(),
          CloudWatchMetrics: [
            {
              Namespace: "VeriMed/Web",
              Dimensions: [["outcome"]],
              Metrics: [{ Name: "BrowserErrorReports", Unit: "Count" }],
            },
          ],
        },
      }),
    );
    await flushWebTracing();
  }
}
