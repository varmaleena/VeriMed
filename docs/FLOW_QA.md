# End-to-end flow inventory — December 9, 2026

This inventory distinguishes deployed evidence from work still required. The app
is not yet a complete clinical verification workflow.

| Route / transition                             | Current behavior                                       | Evidence / remaining check                              |
| ---------------------------------------------- | ------------------------------------------------------ | ------------------------------------------------------- |
| `/` → `/worklist`                              | Redirect to the authenticated worklist                 | Passed in web-verification.json                         |
| `/login` → Cognito → `/worklist`               | Real OAuth/PKCE, secure session                        | `web-verification.json`                                 |
| Anonymous clinical route                       | Redirect to login                                      | Deployed negative browser check                         |
| `/patients`                                    | Live HealthLake synthetic cohort, 20-row pages         | Forward/back pagination passed                          |
| `/worklist`                                    | Real tenant-scoped read; empty before ingestion        | No fabricated encounters                                |
| `/settings`                                    | Theme/density preferences with validated server action | Responsive save/reload checks passed                    |
| Clinical read failure → retry                  | Refresh server data and reset error boundary           | Local typing passed; deployed recovery pending          |
| Sign out → `/login`                            | Auth.js server action                                  | Passed; protected route requires login after sign-out   |
| Browser failure → authenticated report         | Categorical-only SDK and bounded tunnel                | Exact receipt/privacy/forwarding trace passed           |
| Generate encounter → audio → draft             | Not implemented                                        | Phase 2: automate planner/dialogue/Polly/scribe         |
| Workspace → audit → evidence                   | Not implemented                                        | Phase 3                                                 |
| Resolve → human sign-off → ledger/FHIR receipt | Not implemented                                        | Phase 4; unresolved critical findings block sign-off    |
| Fleet → provision/usage                        | Not implemented                                        | Phase 5; existing-account development exception applies |

Next acceptance pass must exercise keyboard navigation, 360/768/1440px widths,
light/dark themes, reduced-motion settings, loading/empty/error/expired-session
states and zero broken navigation. Do not add links or buttons for unfinished
features. The human sign-off remains explicit; voice/data generation can be fully
automated without automating clinical approval.

Unknown-route 404 and its return-to-Worklist link passed in the deployed shell regression.
