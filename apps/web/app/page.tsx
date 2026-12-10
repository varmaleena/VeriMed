import Link from "next/link";
import type { Metadata } from "next";
import styles from "./home.module.css";

export const metadata: Metadata = {
  title: "ChartVigil — Evidence-led clinical governance",
  description:
    "An independent clinical governance platform connecting encounter evidence, patient context, and human review.",
};

function EvidenceIcon({ kind }: { kind: "audio" | "chart" | "review" }) {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.5"
      aria-hidden="true"
    >
      {kind === "audio" ? (
        <path d="M4 10v4m4-9v14m4-17v20m4-17v14m4-9v4" />
      ) : kind === "chart" ? (
        <>
          <rect x="4" y="3" width="16" height="18" rx="3" />
          <path d="M8 8h8M8 12h8M8 16h4" />
        </>
      ) : (
        <>
          <path d="M12 3 4 6v6c0 5 8 9 8 9s8-4 8-9V6l-8-3Z" />
          <path d="m8 12 3 3 5-6" />
        </>
      )}
    </svg>
  );
}

export default function Home() {
  return (
    <div className={styles.home}>
      <a className={styles.skip} href="#main">
        Skip to content
      </a>
      <div className={styles.announcement}>
        <span>Clinical governance, with evidence at the center.</span>
        <a href="#approach">
          Explore the platform <span aria-hidden="true">↗</span>
        </a>
      </div>
      <div className={styles.surface}>
        <header className={styles.header}>
          <Link href="/" className={styles.brand} aria-label="ChartVigil home">
            ∥ ChartVigil
          </Link>
          <nav className={styles.nav} aria-label="Main navigation">
            <a href="#platform">Platform</a>
            <a href="#approach">How it works</a>
            <a href="#teams">For teams</a>
            <a href="#security">Security</a>
          </nav>
          <Link href="/login" className={styles.darkButton}>
            Log in <span aria-hidden="true">↗</span>
          </Link>
        </header>
        <main id="main">
          <section className={styles.hero} aria-labelledby="hero-title">
            <div className={styles.heroGrid}>
              <div>
                <p className={styles.eyebrow}>THE CLINICAL GOVERNANCE LAYER</p>
                <h1 id="hero-title">
                  Confidence in
                  <br />
                  every clinical
                  <br />
                  <span>conversation.</span>
                </h1>
                <p className={styles.heroDescription}>
                  Bring the note, the patient chart, and the source conversation
                  together. Give clinical teams a clearer foundation for review.
                </p>
                <div className={styles.actions}>
                  <Link href="/login" className={styles.darkButton}>
                    Open workspace <span aria-hidden="true">↗</span>
                  </Link>
                  <a href="#approach" className={styles.outlineButton}>
                    Explore the workflow
                  </a>
                </div>
                <p className={styles.small}>
                  For clinical teams and managed service providers.
                </p>
              </div>
              <div className={styles.evidencePanel}>
                <div className={styles.panelTop}>
                  <span>CONNECTED EVIDENCE</span>
                  <span>01 — 03</span>
                </div>
                <h2>
                  One review.
                  <br />
                  The context that matters.
                </h2>
                <div className={styles.evidenceItem}>
                  <span className={styles.evidenceIcon}>
                    <EvidenceIcon kind="audio" />
                  </span>
                  <div>
                    <strong>Encounter audio</strong>
                    <p>The source conversation.</p>
                  </div>
                  <span className={styles.evidenceIndex}>01</span>
                </div>
                <div className={styles.evidenceItem}>
                  <span className={styles.evidenceIcon}>
                    <EvidenceIcon kind="chart" />
                  </span>
                  <div>
                    <strong>Patient context</strong>
                    <p>The chart behind the note.</p>
                  </div>
                  <span className={styles.evidenceIndex}>02</span>
                </div>
                <div className={styles.evidenceItem}>
                  <span className={styles.evidenceIcon}>
                    <EvidenceIcon kind="review" />
                  </span>
                  <div>
                    <strong>Clinical judgment</strong>
                    <p>The human behind the decision.</p>
                  </div>
                  <span className={styles.evidenceIndex}>03</span>
                </div>
                <div className={styles.panelBottom}>
                  Independent evidence. Informed decisions.
                </div>
              </div>
            </div>
          </section>
          <section
            className={styles.foundationStrip}
            aria-label="Platform foundations"
          >
            <span>BUILT ON AWS</span>
            <strong>Amazon Bedrock</strong>
            <strong>AWS HealthScribe</strong>
            <strong>AWS HealthLake</strong>
            <strong>Amazon Cognito</strong>
          </section>
          <section
            id="platform"
            className={styles.platform}
            aria-labelledby="platform-title"
          >
            <div className={styles.platformHeading}>
              <p className={styles.eyebrow}>A MORE CONNECTED REVIEW</p>
              <span>Evidence first. Human decision always.</span>
            </div>
            <h2 id="platform-title">
              Clinical documentation deserves
              <br />
              an independent second look.
            </h2>
            <p className={styles.sectionDescription}>
              Documentation moves quickly. Our platform brings source evidence
              and chart context closer to the people responsible for the record.
            </p>
            <div className={styles.capabilities}>
              <article>
                <EvidenceIcon kind="audio" />
                <h3>Start with what was said.</h3>
                <p>
                  Preserve encounter audio and source transcripts as the
                  foundation for evidence-led review.
                </p>
              </article>
              <article>
                <EvidenceIcon kind="chart" />
                <h3>Keep the chart in context.</h3>
                <p>
                  Connect to FHIR patient records without losing sight of the
                  clinical source.
                </p>
              </article>
              <article>
                <EvidenceIcon kind="review" />
                <h3>Keep the decision human.</h3>
                <p>
                  Design verification around uncertainty, traceable evidence,
                  and accountable clinical judgment.
                </p>
              </article>
            </div>
          </section>
          <section
            id="approach"
            className={styles.approach}
            aria-labelledby="approach-title"
          >
            <div className={styles.sectionHeading}>
              <p className={styles.eyebrow}>THE WORKFLOW</p>
              <h2 id="approach-title">
                From source evidence
                <br />
                to informed review.
              </h2>
            </div>
            <div className={styles.steps}>
              <article>
                <span className={styles.number}>01 / CONNECT</span>
                <h3>Bring the context together.</h3>
                <p>
                  Start with encounter audio, the draft note, and patient
                  records from a connected FHIR store.
                </p>
              </article>
              <article>
                <span className={styles.number}>02 / VERIFY</span>
                <h3>Question the details.</h3>
                <p>
                  The verification workflow under development compares note
                  claims with source evidence and deterministic rules.
                </p>
              </article>
              <article>
                <span className={styles.number}>03 / REVIEW</span>
                <h3>Make an informed decision.</h3>
                <p>
                  Our design surfaces unresolved concerns for the reviewer. Only
                  a human can sign a clinical note.
                </p>
              </article>
            </div>
          </section>
          <section
            id="teams"
            className={styles.teams}
            aria-labelledby="teams-title"
          >
            <div>
              <p className={styles.eyebrow}>
                BUILT AROUND THE PEOPLE RESPONSIBLE
              </p>
              <h2 id="teams-title">
                One shared standard.
                <br />
                Different perspectives.
              </h2>
            </div>
            <div className={styles.teamRows}>
              <article>
                <span>01</span>
                <div>
                  <h3>Clinical teams</h3>
                  <p>
                    Keep source evidence and patient context close to
                    documentation review.
                  </p>
                </div>
              </article>
              <article>
                <span>02</span>
                <div>
                  <h3>Clinical governance leaders</h3>
                  <p>
                    A platform direction centered on traceability, uncertainty,
                    and human accountability.
                  </p>
                </div>
              </article>
              <article>
                <span>03</span>
                <div>
                  <h3>Managed service providers</h3>
                  <p>
                    An AWS-based foundation for operating clinical governance
                    across customer environments.
                  </p>
                </div>
              </article>
            </div>
          </section>
          <section
            id="security"
            className={styles.security}
            aria-labelledby="security-title"
          >
            <div className={styles.sectionHeading}>
              <p className={styles.eyebrow}>A DELIBERATE FOUNDATION</p>
              <h2 id="security-title">
                Security belongs
                <br />
                in the architecture.
              </h2>
            </div>
            <div className={styles.securityGrid}>
              <article>
                <span>01</span>
                <h3>Managed access</h3>
                <p>
                  Organization-managed sign-in through Amazon Cognito and
                  authorization on protected services.
                </p>
              </article>
              <article>
                <span>02</span>
                <h3>Encrypted storage</h3>
                <p>
                  AWS KMS encryption for source evidence and private storage for
                  clinical artifacts.
                </p>
              </article>
              <article>
                <span>03</span>
                <h3>Scoped data access</h3>
                <p>
                  Tenant-scoped requests and database row-level security
                  underpin the workspace.
                </p>
              </article>
              <article>
                <span>04</span>
                <h3>Privacy-aware operations</h3>
                <p>
                  Logs and error reporting are designed to exclude clinical
                  content and direct patient identifiers.
                </p>
              </article>
            </div>
            <p className={styles.securityNote}>
              HIPAA-aligned design, synthetic data only. Current development
              deployment uses an existing AWS account; production isolation and
              acceptance remain separate release gates.
            </p>
          </section>
          <section
            className={styles.principles}
            aria-labelledby="principles-title"
          >
            <p className={styles.eyebrow}>EVIDENCE SUPPORTS. PEOPLE DECIDE.</p>
            <h2 id="principles-title">
              A clearer view.
              <br />A more confident team.
            </h2>
            <p>
              Enter your organization’s workspace to access connected patient
              records and your clinical worklist.
            </p>
            <Link href="/login" className={styles.darkButton}>
              Open ChartVigil <span aria-hidden="true">↗</span>
            </Link>
          </section>
        </main>
        <footer className={styles.footer}>
          <div>
            <Link href="/" className={styles.brand}>
              ∥ ChartVigil
            </Link>
            <p>Evidence-led clinical governance.</p>
          </div>
          <div>
            <p>HIPAA-aligned design, synthetic data only</p>
            <p>
              Development preview · Verification and clinical sign-off are in
              development.
            </p>
          </div>
          <Link href="/login">
            Workspace login <span aria-hidden="true">↗</span>
          </Link>
        </footer>
      </div>
    </div>
  );
}
