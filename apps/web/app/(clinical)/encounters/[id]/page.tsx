import { notFound } from "next/navigation";
import Link from "next/link";
import { readCell } from "../../../../lib/cell-api";
import type { components } from "@verimed/api-client";
import { EvidenceWorkspace } from "./workspace";
export default async function EncounterPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  if (
    !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(id)
  )
    notFound();
  const encounter = await readCell<components["schemas"]["WorkspaceModel"]>(
    `encounters/${id}`,
    new URLSearchParams(),
  );
  if ("unavailable" in encounter)
    return (
      <section className="panel" role="status">
        <h1>Encounter evidence is not ready</h1>
        <p>
          The workflow may still be processing, or the connected service is
          unavailable.
        </p>
        <Link href="/worklist" className="route-link">
          Return to Worklist
        </Link>
      </section>
    );
  return <EvidenceWorkspace encounter={encounter} />;
}
