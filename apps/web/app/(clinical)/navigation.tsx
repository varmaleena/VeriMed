"use client";
import Link from "next/link";
import { usePathname } from "next/navigation";

export function ClinicalNavigation({
  administrator = false,
}: {
  administrator?: boolean;
}) {
  const pathname = usePathname();
  return (
    <nav aria-label="Clinical navigation">
      <Link
        href="/worklist"
        aria-current={pathname === "/worklist" ? "page" : undefined}
      >
        <svg
          className="nav-icon"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.5"
          aria-hidden="true"
        >
          <rect x="4" y="3" width="16" height="18" rx="3" />
          <path d="M8 8h8M8 12h8M8 16h5" />
        </svg>
        Worklist
      </Link>
      <Link
        href="/patients"
        aria-current={pathname === "/patients" ? "page" : undefined}
      >
        <svg
          className="nav-icon"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.5"
          aria-hidden="true"
        >
          <circle cx="12" cy="8" r="4" />
          <path d="M4 21v-2a8 8 0 0 1 16 0v2" />
        </svg>
        Patients
      </Link>
      {administrator && (
        <Link
          href="/admin/simulator"
          aria-current={pathname === "/admin/simulator" ? "page" : undefined}
        >
          <span aria-hidden="true">↗</span> Live simulator
        </Link>
      )}
      <Link
        href="/settings"
        aria-current={pathname === "/settings" ? "page" : undefined}
      >
        <svg
          className="nav-icon"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.5"
          aria-hidden="true"
        >
          <path d="M4 7h16M4 17h16" />
          <circle cx="9" cy="7" r="3" fill="var(--panel)" />
          <circle cx="15" cy="17" r="3" fill="var(--panel)" />
        </svg>
        Settings
      </Link>
    </nav>
  );
}
