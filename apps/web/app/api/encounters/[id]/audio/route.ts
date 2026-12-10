import { cellRequest } from "../../../../../lib/cell-api";
export const runtime = "nodejs";
export async function GET(
  request: Request,
  { params }: { params: Promise<{ id: string }> },
) {
  const { id } = await params;
  if (
    !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(id)
  )
    return new Response(null, { status: 404 });
  const range = request.headers.get("range") ?? "bytes=0-";
  if (!/^bytes=[0-9]{1,12}-[0-9]{0,12}$/.test(range))
    return new Response(null, { status: 416 });
  const response = await cellRequest(
    `encounters/${id}/audio`,
    new URLSearchParams(),
    { headers: { Range: range } },
  );
  if (!response || ![200, 206].includes(response.status))
    return new Response(null, {
      status: response?.status ?? 503,
      headers: { "Cache-Control": "no-store" },
    });
  const output = new Headers({
    "Content-Type": "audio/wav",
    "Cache-Control": "private, no-store",
    "Accept-Ranges": "bytes",
    Vary: "Range",
    "X-Content-Type-Options": "nosniff",
  });
  for (const name of ["Content-Range", "Content-Length"]) {
    const value = response.headers.get(name);
    if (value) output.set(name, value);
  }
  return new Response(response.body, {
    status: response.status,
    headers: output,
  });
}
