import Link from "next/link";

export default function NotFound() {
  return (
    <main className="login">
      <section className="login-panel" aria-labelledby="missing-page-heading">
        <p className="brand">ChartVigil</p>
        <p className="caption">404 · Page unavailable</p>
        <h1 id="missing-page-heading">Page not found</h1>
        <p className="muted">
          Check the address or return to your worklist to continue.
        </p>
        <Link className="route-link" href="/worklist">
          Return to Worklist
        </Link>
      </section>
    </main>
  );
}
