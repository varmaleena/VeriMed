import { randomUUID } from "node:crypto";
import { redirect } from "next/navigation";
import { requireSession } from "../../../../lib/session";
import { readPatients } from "../../../../lib/patients";
import { GeneratorForm } from "./generator-form";
export default async function Simulator({
  searchParams,
}: {
  searchParams: Promise<{ run?: string }>;
}) {
  const query = await searchParams;
  const initialRunId =
    query.run &&
    /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(
      query.run,
    )
      ? query.run
      : undefined;
  const session = await requireSession();
  if (!session.user.roles.includes("TENANT_ADMIN")) redirect("/worklist");
  const patients = await readPatients();
  return (
    <>
      <div className="page-heading">
        <div>
          <h1>Live simulator</h1>
          <p className="muted">
            Real AWS services. Runtime-generated synthetic encounters.
          </p>
        </div>
        <span className="status">Administrator</span>
      </div>
      {"unavailable" in patients ? (
        <section className="panel" role="status">
          <h2>Synthetic patient context is unavailable</h2>
          <p className="muted">
            Generation needs the connected FHIR store. Try again while the
            testing window is active.
          </p>
        </section>
      ) : (
        <GeneratorForm
          patients={patients.items}
          requestKey={randomUUID()}
          initialRunId={initialRunId}
        />
      )}
      <p className="caption simulator-cost">
        Usage is metered. Two active encounters and twenty requests per day are
        permitted in this development cell. A measured 96-second component run
        estimated $0.19 for Polly and HealthScribe; model, guardrail, storage,
        and infrastructure charges are additional.
      </p>
    </>
  );
}
