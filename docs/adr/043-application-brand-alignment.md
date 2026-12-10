# ADR 043: Homepage-aligned application design

Status: Accepted

The owner requested consistent homepage styling throughout the application.
The clinical shell, login, tables, settings, loading, errors, and pagination now
share warm off-white surfaces, black actions, muted neutrals, and rounded controls.
Default appearance is light to match first arrival from the public homepage.
Explicit dark and system choices remain functional, using warm charcoal neutrals.
Compact table density remains available and clinical severity colors remain distinct.
Public navigation CSS is isolated from authenticated navigation styles.
The homepage now explains product purpose, workflow, audiences, and implemented safeguards.
Unfinished verification and clinical sign-off are disclosed; no invented customer logos,
scores, patient records, testimonials, or certifications are shown.
Cognito classic login branding is defined through CloudFormation using documented selectors.
No authentication, authorization, or clinical data behavior is relaxed by this change.
This owner-directed palette supersedes the original blue action color in docs/04.
