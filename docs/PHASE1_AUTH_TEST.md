# ChartVigil authentication slice

The working display name is ChartVigil. Repository packages and AWS resources retain their VeriMed identifiers. Name availability has not been legally cleared.
Phase 0 acceptance is green; Phase 1 remains open until its outstanding deployed checks pass.

The hosted dev app is https://dgk7i2snnkp21.cloudfront.net. It uses the same Cognito pool
as local development. Its real browser login reached Worklist with zero CSP violations
on December 8. Automated probe identities are invitation-suppressed and removed afterward.

Start the local app from the repository root after the dev identity stack and local environment are configured.

```powershell
& 'C:\Program Files\nodejs\npm.cmd' --prefix apps/web run dev
```

Open http://localhost:3000/login and use the Cognito invitation delivered to your email.

The owner requested password-only demo sign-in. The deployed demo uses `demoWithoutMfa=true`, so skip TOTP enrollment and expect password-only login in steps 3 and 6. The standard configuration still requires TOTP when that context flag is false. See ADR 007.

1. Open /worklist in a private browser window. Expect a redirect to /login.
2. Choose hospital sign-in. Enter the invited email and temporary password.
3. Set a new password if prompted. Demo sign-in skips TOTP; the standard configuration requires enrollment.
4. Expect the protected shell with the configured dev tenant name and Worklist connection status.
5. Sign out. Refresh /worklist and expect another redirect to /login.
6. Sign in again. Expect a fresh Cognito login; a TOTP challenge applies to the standard configuration.
7. After the fifteen-minute token lifetime, request /worklist. Expect login to be required again.
8. Check /api/auth/session. It must contain no Cognito access, ID, or refresh token.

Human TOTP and visual checks remain pending until performed. Hosted demo MFA is deliberately disabled.
The dev identity stack deployed successfully and the requested test invitation was issued.
The identity stack is separate so the first slice can be verified before adding ECS, the API and clinical data.
Framework logs contain operational categories only. Manual web spans use an allowlisted projection;
the API-to-database path is verified, and complete hosted trace delivery is recorded separately in web-verification.json.
Remote Sentry delivery remains blocked by the missing project/DSN.
