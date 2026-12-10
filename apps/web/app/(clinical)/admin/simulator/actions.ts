"use server";
import { randomUUID } from "node:crypto";
import { cellRequest, readCell } from "../../../../lib/cell-api";
import { requireSession } from "../../../../lib/session";
import type { components } from "@verimed/api-client";

export type GenerationState = { runId?: string; error?: string };
export async function generateEncounter(
  _previous: GenerationState,
  form: FormData,
): Promise<GenerationState> {
  const session = await requireSession();
  if (!session.user.roles.includes("TENANT_ADMIN"))
    return { error: "Only a tenant administrator can generate encounters." };
  const patient = form.get("patient_id");
  const key = form.get("idempotency_key");
  if (
    typeof patient !== "string" ||
    !/^[A-Za-z0-9.-]{1,64}$/.test(patient) ||
    typeof key !== "string" ||
    !/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/.test(
      key,
    )
  )
    return {
      error: "Choose a patient and reload this page before trying again.",
    };
  const response = await cellRequest(
    "simulator/encounters",
    new URLSearchParams(),
    {
      method: "POST",
      headers: { "Content-Type": "application/json", "Idempotency-Key": key },
      body: JSON.stringify({ patient_id: patient, mode: "organic" }),
    },
  );
  if (response?.status === 410)
    return { error: "The synthetic-data testing window has ended." };
  if (response?.status === 429)
    return {
      error:
        "Generation capacity is limited. Wait for active encounters to finish before trying again.",
    };
  if (response?.status !== 202)
    return {
      error:
        "Generation could not be confirmed. Check the Worklist before starting another request.",
    };
  const receipt =
    (await response.json()) as components["schemas"]["MutationReceipt"];
  return { runId: receipt.resource_id };
}
export async function readGeneration(runId: string) {
  if (!/^[0-9a-f-]{36}$/.test(runId)) return { unavailable: true as const };
  return readCell<components["schemas"]["RunStatus"]>(
    `ingestion/${runId}`,
    new URLSearchParams(),
  );
}
export async function newGenerationKey() {
  await requireSession();
  return randomUUID();
}
