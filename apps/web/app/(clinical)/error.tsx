"use client";
import { useEffect } from "react";
import { reportBrowserError } from "../../lib/browser-error-client";

export default function ClinicalError({
  retry,
}: {
  error: unknown;
  retry: () => void;
}) {
  useEffect(() => {
    reportBrowserError("APP_RENDER_UNAVAILABLE");
  }, []);
  return (
    <section className="panel" role="alert">
      <h1>This page is temporarily unavailable</h1>
      <p>
        Try again shortly. Your review requires the connected clinical services.
      </p>
      <button type="button" onClick={retry}>
        Try again
      </button>
    </section>
  );
}
