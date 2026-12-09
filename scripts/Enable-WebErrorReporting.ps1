param(
    [Parameter(Mandatory)][ValidatePattern('^[a-z0-9-]+/[a-z0-9-]+$')][string]$Target,
    [string]$AwsProfile = "default",
    [switch]$CreateProject
)
$ErrorActionPreference = "Stop"
$repoRoot = Split-Path -Parent $PSScriptRoot
$account = (& aws sts get-caller-identity --profile $AwsProfile --query Account --output text).Trim()
if ($LASTEXITCODE -ne 0 -or $account -ne "160885292760") { throw "Only the existing authorized dev account is supported" }
$json = & aws cloudformation describe-stacks --stack-name CellWebAssets --profile $AwsProfile --region us-east-1 --output json
if ($LASTEXITCODE -ne 0) { throw "Cannot inspect existing web assets" }
$stack = ($json | ConvertFrom-Json).Stacks[0]
$tags = @{}
foreach ($tag in $stack.Tags) { $tags[$tag.Key] = $tag.Value }
if ($stack.StackStatus -notin @("CREATE_COMPLETE", "UPDATE_COMPLETE") -or $tags.Project -ne "verimed" -or $tags.Env -ne "dev" -or $tags.Tenant -ne "a") { throw "The stable tagged dev web assets are required" }
$keyArn = ($stack.Outputs | Where-Object OutputKey -EQ KeyArn).OutputValue
if (-not $keyArn) { throw "The existing web encryption key is required" }
$values = @{ AWS_PROFILE = $AwsProfile; AWS_REGION = "us-east-1"; VERIMED_CELL_ACCOUNT = $account; VERIMED_WEB_KEY_ARN = $keyArn; PYTHONPATH = (Join-Path $repoRoot "services/api"); GOMAXPROCS = "2"; GOMEMLIMIT = "512MiB" }
$previous = @{}
foreach ($name in $values.Keys) { $previous[$name] = [Environment]::GetEnvironmentVariable($name); [Environment]::SetEnvironmentVariable($name, $values[$name]) }
$assembly = Join-Path $repoRoot (".phase1-api/browser-destination-" + [guid]::NewGuid().ToString("N"))
Push-Location $repoRoot
try {
    & node infra/cdk/node_modules/typescript/bin/tsc -p infra/cdk/tsconfig.json
    if ($LASTEXITCODE -ne 0) { throw "CDK compilation failed" }
    & node infra/cdk/node_modules/aws-cdk/bin/cdk synth CellWebErrorReporting --app "node infra/cdk/dist/app.js" -c cellWebErrorReporting=true -c env=dev -c cell=a --output $assembly --quiet
    if ($LASTEXITCODE -ne 0) { throw "Browser destination security synthesis failed" }
    & node infra/cdk/node_modules/aws-cdk/bin/cdk deploy CellWebErrorReporting --app $assembly --profile $AwsProfile --require-approval never
    if ($LASTEXITCODE -ne 0) { throw "Browser destination deployment failed" }
    $arguments = @("services/api/web_sentry_destination.py", $Target, "--profile", $AwsProfile)
    if ($CreateProject) { $arguments += "--create-project" }
    & .venv/Scripts/python.exe @arguments
    if ($LASTEXITCODE -ne 0) { throw "Browser destination configuration failed; no account token was deployed" }
    Write-Output "Browser ingestion destination configured. Deploy and verify the web bundle before claiming remote delivery."
} finally {
    Pop-Location
    foreach ($name in $previous.Keys) { [Environment]::SetEnvironmentVariable($name, $previous[$name]) }
}
