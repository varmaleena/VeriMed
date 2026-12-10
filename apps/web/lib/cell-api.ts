import "server-only";
import { headers } from "next/headers";
import { getToken } from "next-auth/jwt";
import { requireSession } from "./session";
import { redirect } from "next/navigation";
import { startCellRead, flushWebTracing } from "./web-tracing";

export interface Unavailable {
  unavailable: true;
  expired?: true;
}
export type CellResource =
  | "encounters"
  | "patients"
  | "simulator/encounters"
  | `encounters/${string}`
  | `ingestion/${string}`;

export async function cellRequest(
  resource: CellResource,
  params = new URLSearchParams(),
  init: RequestInit = {},
): Promise<Response | null> {
  await requireSession();
  const id = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}";
  if (
    !["encounters", "patients", "simulator/encounters"].includes(resource) &&
    !new RegExp(`^(?:encounters/${id}(?:/audio)?|ingestion/${id})$`).test(
      resource,
    )
  )
    throw new Error("Invalid cell resource");
  const base = process.env.CELL_API_URL;
  if (!base) throw new Error("Encounter service is awaiting configuration.");
  const secureCookie =
    new URL(process.env.AUTH_URL ?? "http://localhost:3000").protocol ===
    "https:";
  const cookieName = secureCookie
    ? "__Secure-authjs.session-token"
    : "authjs.session-token";
  const token = await getToken({
    req: { headers: await headers() },
    secret: process.env.AUTH_SECRET,
    secureCookie,
    cookieName,
    salt: cookieName,
  });
  if (!token || typeof token.accessToken !== "string") redirect("/login");
  const url = new URL(base + "/" + resource);
  url.search = params.toString();
  const requestHeaders = await headers();
  const operation = startCellRead(requestHeaders.get("traceparent"));
  const outgoing = new Headers(init.headers);
  outgoing.set("Authorization", `Bearer ${token.accessToken}`);
  if (operation.traceparent) outgoing.set("traceparent", operation.traceparent);
  const response = await fetch(url, {
    ...init,
    headers: outgoing,
    cache: "no-store",
    redirect: "manual",
    signal: AbortSignal.timeout(28000),
  }).catch(() => null);
  if (response)
    operation.span.setAttribute("http.response.status_code", response.status);
  else operation.span.setStatus({ code: 2 });
  operation.span.end();
  await flushWebTracing();
  if (response?.status === 401) redirect("/login");
  return response;
}

export async function readCell<T>(
  resource: CellResource,
  params: URLSearchParams,
): Promise<T | Unavailable> {
  const response = await cellRequest(resource, params);
  if (!response) return { unavailable: true };
  if (response.status === 403)
    throw new Error("Your account does not have access to this clinical data.");
  if (response.status === 410) return { unavailable: true, expired: true };
  if (!response.ok) return { unavailable: true };
  try {
    return (await response.json()) as T;
  } catch {
    return { unavailable: true };
  }
}
