import "server-only";
import {
  context,
  defaultTextMapGetter,
  defaultTextMapSetter,
  ROOT_CONTEXT,
  trace,
} from "@opentelemetry/api";
import {
  NodeTracerProvider,
  ParentBasedSampler,
  TraceIdRatioBasedSampler,
  SimpleSpanProcessor,
  type SpanExporter,
  type ReadableSpan,
} from "@opentelemetry/sdk-trace-node";
import {
  ExportResultCode,
  W3CTraceContextPropagator,
  type ExportResult,
} from "@opentelemetry/core";
import { PutTraceSegmentsCommand, XRayClient } from "@aws-sdk/client-xray";
import { traceDocument } from "./trace-document";

// Next.js compiles instrumentation and route modules separately; module-local
// state does not reliably share the configured provider between those bundles.
const tracingState = globalThis as typeof globalThis & {
  verimedWebTracer?: NodeTracerProvider;
};
const propagator = new W3CTraceContextPropagator();

class OperationalExporter implements SpanExporter {
  private readonly client = new XRayClient({
    region: process.env.AWS_REGION,
    maxAttempts: 1,
  });
  export(spans: ReadableSpan[], done: (result: ExportResult) => void): void {
    const documents = spans
      .map(traceDocument)
      .filter((value) => value !== null);
    if (!documents.length) {
      done({ code: ExportResultCode.SUCCESS });
      return;
    }
    this.client
      .send(
        new PutTraceSegmentsCommand({
          TraceSegmentDocuments: documents.map((value) =>
            JSON.stringify(value),
          ),
        }),
        { abortSignal: AbortSignal.timeout(1200) },
      )
      .then((result) => {
        if (result.UnprocessedTraceSegments?.length)
          throw new Error("TRACE_REJECTED");
        done({ code: ExportResultCode.SUCCESS });
      })
      .catch(() => {
        console.error("TRACE_EXPORT_FAILED");
        done({ code: ExportResultCode.FAILED });
      });
  }
  async shutdown(): Promise<void> {
    this.client.destroy();
  }
}

export function configureWebTracing(): void {
  if (
    tracingState.verimedWebTracer ||
    process.env.VERIMED_HOSTED_WEB !== "true"
  )
    return;
  tracingState.verimedWebTracer = new NodeTracerProvider({
    sampler: new ParentBasedSampler({
      root: new TraceIdRatioBasedSampler(0.05),
    }),
    spanProcessors: [new SimpleSpanProcessor(new OperationalExporter())],
    forceFlushTimeoutMillis: 1500,
  });
  // Next.js owns the global provider. Manual clinical spans use this private provider
  // so framework registration order cannot silently disable their exporter.
}

export function startCellRead(incoming: string | null) {
  configureWebTracing();
  const parent =
    incoming && /^00-[0-9a-f]{32}-[0-9a-f]{16}-0[01]$/.test(incoming)
      ? propagator.extract(
          ROOT_CONTEXT,
          { traceparent: incoming },
          defaultTextMapGetter,
        )
      : context.active();
  const span = (tracingState.verimedWebTracer ?? trace)
    .getTracer("chartvigil.web")
    .startSpan("web.cell.read", {}, parent);
  const carrier: Record<string, string> = {};
  propagator.inject(
    trace.setSpanContext(ROOT_CONTEXT, span.spanContext()),
    carrier,
    defaultTextMapSetter,
  );
  return { span, traceparent: carrier.traceparent };
}

export async function flushWebTracing(): Promise<void> {
  try {
    await tracingState.verimedWebTracer?.forceFlush();
  } catch {
    console.error("TRACE_EXPORT_FAILED");
  }
}

export function startBrowserErrorReport(incoming: string | null) {
  configureWebTracing();
  const parent =
    incoming && /^00-[0-9a-f]{32}-[0-9a-f]{16}-0[01]$/.test(incoming)
      ? propagator.extract(
          ROOT_CONTEXT,
          { traceparent: incoming },
          defaultTextMapGetter,
        )
      : ROOT_CONTEXT;
  return (tracingState.verimedWebTracer ?? trace)
    .getTracer("chartvigil.web")
    .startSpan("web.error-report.forward", {}, parent);
}
