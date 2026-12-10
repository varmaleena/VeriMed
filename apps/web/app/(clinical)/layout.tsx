import { signOut } from "../../auth";
import Link from "next/link";
import { requireSession } from "../../lib/session";
import { ClinicalNavigation } from "./navigation";
import { BrowserErrorReporting } from "./error-reporting";
import { browserErrorConfig } from "../../lib/browser-error-server";
export default async function ClinicalLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  const session = await requireSession();
  const errorConfig = await browserErrorConfig();
  const tenant = process.env.VERIMED_TENANT_NAME;
  if (!tenant) throw new Error("VERIMED_TENANT_NAME is required");
  return (
    <div className="shell">
      {errorConfig && <BrowserErrorReporting config={errorConfig} />}
      <a className="skip" href="#content">
        Skip to content
      </a>
      <header>
        <Link href="/" className="brand" aria-label="ChartVigil home">
          âˆ¥ ChartVigil
        </Link>
        <span className="tenant">{tenant}</span>
        <span className="identity">
          {session.user.name ?? "Hospital account"}
        </span>
        <form
          action={async () => {
            "use server";
            await signOut({ redirectTo: "/login" });
          }}
        >
          <button className="secondary">Sign out</button>
        </form>
      </header>
      <aside>
        <div>
          <p className="nav-label">Clinical workspace</p>
          <ClinicalNavigation
            administrator={session.user.roles.includes("TENANT_ADMIN")}
          />
        </div>
        <p className="caption">
          HIPAA-aligned design,
          <br />
          synthetic data only
        </p>
      </aside>
      <main id="content" tabIndex={-1}>
        {children}
      </main>
    </div>
  );
}
