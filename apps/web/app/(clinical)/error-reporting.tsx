"use client";
import { useEffect } from "react";
import {
  initializeBrowserErrors,
  reportBrowserError,
} from "../../lib/browser-error-client";
import type { BrowserErrorConfig } from "../../lib/browser-error-contract";

export function BrowserErrorReporting({
  config,
}: {
  config: BrowserErrorConfig;
}) {
  useEffect(() => {
    initializeBrowserErrors(config);
    const report = () => reportBrowserError("BROWSER_RUNTIME_UNAVAILABLE");
    window.addEventListener("error", report);
    window.addEventListener("unhandledrejection", report);
    return () => {
      window.removeEventListener("error", report);
      window.removeEventListener("unhandledrejection", report);
    };
  }, [config]);
  return null;
}
