# ADR 029: Respect CloudFront forwarding-header restrictions

Date: 2026-12-08
Status: Accepted; live verification recorded separately.

The hosted viewer function was intended to reject spoofed host and forwarding metadata.
AWS CloudFront rejects functions that add X-Forwarded-Proto, returning FunctionValidationError/502.
The previous VM-only test checked function output but did not model that platform restriction.
Remove the restricted protocol-header assignment and unnecessary forwarded-port assignment.
Keep host validation against CloudFront's distribution context and overwrite X-Forwarded-Host.
Drop untrusted Forwarded and baggage headers; never log request headers or cookies.
Auth.js derives its canonical HTTPS origin from fixed, validated AUTH_URL configuration.
Next.js server actions compare Origin against the trusted forwarded hostname.
Require both infrastructure tests and a real hosted browser sign-in before passing acceptance.
The failed preflight created no temporary Cognito user; no clinical data was exposed.
The fix is deployed through CDK rather than changing the edge function in the console.
Source: https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/edge-function-restrictions-all.html
