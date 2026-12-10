import { signIn } from "../../auth";
import Link from "next/link";
export const dynamic = "force-dynamic";
export default function Login() {
  const configured = Boolean(
    process.env.AUTH_COGNITO_ID &&
    process.env.AUTH_COGNITO_SECRET &&
    process.env.AUTH_COGNITO_ISSUER &&
    process.env.AUTH_SECRET,
  );
  return (
    <main className="login">
      <Link href="/" className="login-back">
        ← Back to ChartVigil
      </Link>
      <section className="login-panel">
        <p className="brand">
          <Link href="/">∥ ChartVigil</Link>
        </p>
        <p className="login-eyebrow">Your clinical workspace</p>
        <h1>Welcome back.</h1>
        <p className="muted">
          Sign in with your hospital account to continue to your workspace.
        </p>
        {configured ? (
          <form
            action={async () => {
              "use server";
              await signIn("cognito", { redirectTo: "/worklist" });
            }}
          >
            <button type="submit">Sign in with your hospital account</button>
          </form>
        ) : (
          <p role="status">Hospital sign-in is awaiting configuration.</p>
        )}
        <p className="login-security">
          Access is managed by your organization. Contact your administrator if
          you need an account.
        </p>
        <p className="caption">HIPAA-aligned design, synthetic data only</p>
      </section>
    </main>
  );
}
