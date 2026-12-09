# ADR 035: Explicit VPC Lambda execution permissions

Date: 2026-12-09
Status: Accepted.

The initial CellCksAccess deployment failed: custom execution roles lacked ENI rights.
CDK did not supply the required permissions for these explicitly supplied roles.
Use an inline policy at role creation for both cell probes and the hub API runtime.
Grant only AWS's six documented Hyperplane network-interface lifecycle operations.
AWS requires Resource:* for this set; document that narrow cdk-nag suppression.
Remove the inaccurate managed-policy suppression; do not attach broader service access.
Regression assertions inspect each VPC function's actual execution role inline policies.
The failed dev stack's two retained log groups had zero streams and were removed.
Its exact unused KMS key was scheduled for deletion with a seven-day recovery window.
No existing cell foundation resources or clinical records were removed.
Source: https://docs.aws.amazon.com/lambda/latest/dg/configuration-vpc.html
