/** The owner's single-account exception is explicit and restricted to development. */
export function verifyHubTopology(
  stage: string,
  hub: string,
  cell: string,
  singleAccountDev: boolean,
): void {
  if (!/^[0-9]{12}$/.test(hub) || !/^[0-9]{12}$/.test(cell))
    throw new Error("Explicit hub and cell account IDs are required");
  if (singleAccountDev && stage !== "dev")
    throw new Error("Single-account hosting is permitted only in dev");
  if (hub === cell && !(stage === "dev" && singleAccountDev))
    throw new Error(
      "Separate hub/cell accounts are required outside the explicit dev exception",
    );
}
