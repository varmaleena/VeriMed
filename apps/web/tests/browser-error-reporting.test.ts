import { test } from "node:test";
import { deepEqual, equal, match, ok, throws } from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import {
  browserDestination,
  browserEnvelopeCode,
  browserErrorCodes,
  canReportBrowserError,
  makeBrowserEnvelope,
  sameOriginBrowserReport,
  scrubBrowserEvent,
} from "../lib/browser-error-contract";

const eventId = "1".repeat(32);
const code = "BROWSER_RUNTIME_UNAVAILABLE";
const release = "b".repeat(40);
function envelope(payload: object, item = "event", headerId = eventId): string {
  return [
    JSON.stringify({
      event_id: headerId,
      dsn: "https://unit-private-marker.invalid",
    }),
    JSON.stringify({ type: item }),
    JSON.stringify({ ...payload, release }),
  ].join("\n");
}

test("browser reports remove scope and original exception data before serialization", () => {
  const scrubbed = scrubBrowserEvent({
    event_id: eventId,
    message: code,
    user: { email: "unit-private-marker" },
    request: { headers: { authorization: "unit-private-marker" } },
    extra: { patient: "unit-private-marker" },
    exception: { values: [{ value: "unit-private-marker" }] },
    breadcrumbs: [{ message: "unit-private-marker" }],
    contexts: { trace: "unit-private-marker" },
  });
  deepEqual(scrubbed, {
    type: undefined,
    event_id: eventId,
    message: code,
    platform: "javascript",
    level: "error",
  });
  ok(!JSON.stringify(scrubbed).includes("unit-private-marker"));
  equal(
    scrubBrowserEvent({ event_id: eventId, message: "unit-private-marker" }),
    null,
  );
  equal(
    scrubBrowserEvent({ event_id: "unit-private-marker", message: code }),
    null,
  );
});

test("tunnel accepts one categorical event and rejects other envelope kinds, mismatched IDs and oversized UTF-8", () => {
  const payload = {
    event_id: eventId,
    message: code,
    extra: { private: "unit-private-marker" },
  };
  equal(browserEnvelopeCode(envelope(payload), release), code);
  equal(browserEnvelopeCode(envelope(payload), "c".repeat(40)), null);
  for (const type of [
    "attachment",
    "session",
    "transaction",
    "log",
    "profile",
    "replay_event",
  ])
    equal(browserEnvelopeCode(envelope(payload, type), release), null);
  equal(browserEnvelopeCode(envelope(payload) + "\n{}\n{}", release), null);
  equal(
    browserEnvelopeCode(envelope(payload, "event", "2".repeat(32)), release),
    null,
  );
  equal(browserEnvelopeCode("not-json\n{}\n{}", release), null);
  equal(
    browserEnvelopeCode(
      envelope({ ...payload, extra: "µ".repeat(9000) }),
      release,
    ),
    null,
  );
});

test("server rebuilds identifiers and provenance independently of the client envelope", () => {
  const config = {
    dsn: "not-used-for-event-construction",
    environment: "dev" as const,
    release: "a".repeat(40),
  };
  const result = makeBrowserEnvelope(code, config);
  const lines = result.body.trimEnd().split("\n");
  const payload = JSON.parse(lines[2]) as Record<string, unknown>;
  match(result.eventId, /^[0-9a-f]{32}$/);
  ok(result.eventId !== eventId);
  deepEqual(Object.keys(payload).sort(), [
    "environment",
    "event_id",
    "level",
    "message",
    "platform",
    "release",
    "timestamp",
  ]);
  equal(payload.release, config.release);
  equal(payload.message, code);
  throws(() =>
    makeBrowserEnvelope(code, { ...config, release: "unit-private-marker" }),
  );
});

test("destination parsing cannot become a user-selected proxy or carry credentials", () => {
  const dsn = `https://${"a".repeat(32)}@o123.ingest.us.sentry.io/456`;
  const parsed = browserDestination(dsn);
  ok(parsed);
  equal(new URL(parsed.endpoint).origin, "https://o123.ingest.us.sentry.io");
  equal(new URL(parsed.endpoint).pathname, "/api/456/envelope/");
  for (const invalid of [
    dsn.replace("https:", "http:"),
    dsn + "?private=unit-private-marker",
    dsn + "#unit-private-marker",
    dsn.replace("sentry.io", "sentry.io.evil.invalid"),
    dsn.replace("@", ":unit-private-marker@"),
    dsn.replace("/456", "/456/elsewhere"),
  ])
    equal(browserDestination(invalid), null);
});

test("reporting requires a valid role, unexpired session and same-origin browser request", () => {
  ok(
    canReportBrowserError({
      roles: ["PHYSICIAN"],
      expiresAt: Date.now() / 1000 + 60,
    }),
  );
  for (const user of [
    undefined,
    { roles: [], expiresAt: Date.now() / 1000 + 60 },
    { roles: ["PHYSICIAN"], expiresAt: 0 },
    { roles: ["TENANT_ADMIN"], expiresAt: NaN },
  ])
    equal(canReportBrowserError(user), false);
  ok(
    sameOriginBrowserReport(
      "https://unit.cloudfront.net",
      "same-origin",
      "https://unit.cloudfront.net",
    ),
  );
  equal(
    sameOriginBrowserReport(
      "https://unit.cloudfront.net.evil.invalid",
      "same-origin",
      "https://unit.cloudfront.net",
    ),
    false,
  );
  equal(
    sameOriginBrowserReport(
      "https://unit.cloudfront.net",
      "cross-site",
      "https://unit.cloudfront.net",
    ),
    false,
  );
  equal(sameOriginBrowserReport(null, null, undefined), false);
});

test("the published browser-event schema retains the runtime code allowlist", () => {
  const schema = JSON.parse(
    readFileSync(
      join(
        __dirname,
        "../../../packages/api-client/browser-error-report.schema.json",
      ),
      "utf8",
    ),
  ) as { properties: { message: { enum: string[] } } };
  deepEqual(schema.properties.message.enum, [...browserErrorCodes]);
});
