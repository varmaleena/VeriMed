"use client";
import { useEffect } from "react";
import { reportBrowserError } from "../../../lib/browser-error-client";

export default function PatientsError({ retry }: { retry: () => void }) {
  useEffect(() => {
    reportBrowserError("APP_RENDER_UNAVAILABLE");
  }, []);
  return (
    <>
      <h1>Patients</h1>
      <section className="panel" role="alert">
        <h2>Patient records could not be loaded</h2>
        <p className="muted">
          Retry or ask your tenant administrator to check your access.
        </p>
        <button type="button" onClick={retry}>
          Try again
        </button>
      </section>
    </>
  );
}
