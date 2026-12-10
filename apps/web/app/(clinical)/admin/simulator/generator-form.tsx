"use client";
import { useActionState, useEffect, useState } from "react";
import Link from "next/link";
import type { components } from "@verimed/api-client";
import {
  generateEncounter,
  readGeneration,
  type GenerationState,
} from "./actions";

type Run = components["schemas"]["RunStatus"];
const stages = [
  "PLANNING",
  "DIALOGUE",
  "AUDIO",
  "SCRIBE",
  "NORMALIZING",
  "READY",
];
const labels = [
  "Plan encounter",
  "Write dialogue",
  "Render audio",
  "Process with HealthScribe",
  "Preserve evidence",
  "Ready for review",
];
export function GeneratorForm({
  patients,
  requestKey,
  initialRunId,
}: {
  patients: components["schemas"]["PatientSummary"][];
  requestKey: string;
  initialRunId?: string;
}) {
  const [state, action, pending] = useActionState<GenerationState, FormData>(
    generateEncounter,
    initialRunId ? { runId: initialRunId } : {},
  );
  const [run, setRun] = useState<Run | null>(null);
  const [unavailable, setUnavailable] = useState(false);
  useEffect(() => {
    if (!state.runId) return;
    const id = state.runId;
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let failures = 0;
    async function poll() {
      try {
        const result = await readGeneration(id);
        if (cancelled) return;
        if ("unavailable" in result) {
          failures++;
          setUnavailable(true);
        } else {
          failures = 0;
          setUnavailable(false);
          setRun(result);
          if (["READY", "FAILED"].includes(result.stage)) return;
        }
      } catch {
        if (cancelled) return;
        failures++;
        setUnavailable(true);
      }
      if (!cancelled && failures < 6)
        timer = setTimeout(() => void poll(), 5000);
    }
    void poll();
    return () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
    };
  }, [state.runId]);
  const active = run ? stages.indexOf(run.stage) : 0;
  return (
    <section className="panel simulator-panel">
      <h2>Generate a live encounter</h2>
      <p className="muted">
        Use a synthetic patient from the connected FHIR store. Speech and model
        services run on AWS.
      </p>
      {!state.runId ? (
        <form action={action} className="generation-form">
          <input type="hidden" name="idempotency_key" value={requestKey} />
          <label htmlFor="patient_id">Synthetic patient</label>
          <select name="patient_id" id="patient_id" required disabled={pending}>
            <option value="">Select a patient</option>
            {patients.map((patient) => (
              <option value={patient.id} key={patient.id}>
                {patient.display_token} Â·{" "}
                {patient.birth_year ?? "Year not recorded"} Â·{" "}
                {patient.sex ?? "Sex not recorded"}
              </option>
            ))}
          </select>
          <p className="caption">
            Organic mode Â· Chart-informed dialogue â†’ Polly â†’ HealthScribe
            â†’ source evidence. Clinical audit has not run.
          </p>
          <button type="submit" disabled={pending || patients.length === 0}>
            {pending ? "Submitting encounterâ€¦" : "Generate encounter â†—"}
          </button>
          {state.error && <p role="alert">{state.error}</p>}
        </form>
      ) : (
        <div>
          <p className="generation-stage" role="status" aria-live="polite">
            {run?.stage === "FAILED"
              ? "Generation failed"
              : run?.stage === "READY"
                ? "Source evidence is ready"
                : unavailable
                  ? "Connection interrupted. The workflow may still be running."
                  : "Your encounter is being processed on AWS."}
          </p>
          <ol className="generation-progress">
            {labels.map((label, index) => (
              <li
                key={label}
                aria-current={index === active ? "step" : undefined}
              >
                <span aria-hidden="true">
                  {index < active ? "âœ“" : String(index + 1).padStart(2, "0")}
                </span>
                <div>
                  {label}
                  <small>
                    {index < active
                      ? "Completed"
                      : index === active
                        ? run?.stage === "READY"
                          ? "Completed"
                          : "Current stage"
                        : "Waiting"}
                  </small>
                </div>
              </li>
            ))}
          </ol>
          {run?.stage === "FAILED" && (
            <p role="alert">
              The workflow stopped safely. No successful verification is
              implied. Reason:{" "}
              {run.failure_reason?.toLowerCase().replaceAll("_", " ") ??
                "Service unavailable"}
              .
            </p>
          )}
          {run?.stage === "READY" && (
            <Link className="route-link" href={`/encounters/${state.runId}`}>
              Open encounter â†—
            </Link>
          )}
          <p className="caption generation-receipt">
            You can leave this page while AWS processes the encounter. Keep this
            receipt: <code>{state.runId}</code>
          </p>
          <Link href={`/admin/simulator?run=${state.runId}`}>
            Resume this generation
          </Link>
          {" · "}
          <Link href="/worklist">Return to Worklist</Link>
        </div>
      )}
    </section>
  );
}
