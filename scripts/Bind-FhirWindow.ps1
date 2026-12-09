param(
    [Parameter(Mandatory)][string]$BundlePath,
    [string]$AwsProfile = "default",
    [string]$Region = "us-east-1"
)
$ErrorActionPreference = "Stop"
$repoRoot = Split-Path -Parent $PSScriptRoot
$bundle = (Resolve-Path -LiteralPath $BundlePath).Path
$manifest = Get-Content (Join-Path $bundle "build-manifest.json") -Raw | ConvertFrom-Json
if ($manifest.architecture -ne "arm64" -or $manifest.runtime -ne "python3.12") { throw "A verified Linux ARM API bundle is required" }
foreach ($module in $manifest.modules.PSObject.Properties) {
    $source = Join-Path $repoRoot ("services/api/app/" + $module.Name)
    $target = Join-Path $bundle ("app/" + $module.Name)
    if ((Get-FileHash -LiteralPath $source).Hash.ToLowerInvariant() -ne $module.Value -or (Get-FileHash -LiteralPath $target).Hash.ToLowerInvariant() -ne $module.Value) { throw "The API bundle is stale or its integrity check failed" }
}
$account = (& aws sts get-caller-identity --profile $AwsProfile --query Account --output text).Trim()
if ($LASTEXITCODE -ne 0 -or $account -ne "160885292760") { throw "Only the existing authorized dev account is supported" }
function Read-Stack([string]$name) {
    $json = & aws cloudformation describe-stacks --stack-name $name --profile $AwsProfile --region $Region --output json
    if ($LASTEXITCODE -ne 0) { throw "Cannot inspect $name" }
    $stack = ($json | ConvertFrom-Json).Stacks[0]
    $tags = @{}
    foreach ($tag in $stack.Tags) { $tags[$tag.Key] = $tag.Value }
    if ($tags.Project -ne "verimed" -or $tags.Env -ne "dev" -or $tags.Tenant -ne "a" -or $stack.StackStatus -notin @("CREATE_COMPLETE", "UPDATE_COMPLETE")) { throw "A stable tagged dev cell a stack is required: $name" }
    return $stack
}
function Outputs($stack) {
    $values = @{}
    foreach ($item in $stack.Outputs) { $values[$item.OutputKey] = $item.OutputValue }
    return $values
}
$window = Outputs (Read-Stack "CellFhirDemo")
$worklist = Outputs (Read-Stack "CellWorklist")
$identity = Outputs (Read-Stack "CellIdentity")
if ($window.ExpiresAt -is [DateTime]) { $expiry = [DateTimeOffset]::new($window.ExpiresAt).ToUniversalTime() }
elseif ($window.ExpiresAt -is [DateTimeOffset]) { $expiry = $window.ExpiresAt.ToUniversalTime() }
else { $expiry = [DateTimeOffset]::Parse([string]$window.ExpiresAt, [Globalization.CultureInfo]::InvariantCulture).ToUniversalTime() }
if ($expiry -le [DateTimeOffset]::UtcNow -or $expiry -gt [DateTimeOffset]::UtcNow.AddHours(48)) { throw "An existing approved two-day FHIR window is required; this command never extends it" }
if ($window.FhirArn -notmatch "^arn:aws:healthlake:$($Region):$($account):datastore/fhir/[0-9a-f]{32}$") { throw "Unexpected FHIR account or region" }
$resourceJson = & aws cloudformation list-stack-resources --stack-name CellFhirDemo --profile $AwsProfile --region $Region --output json
if ($LASTEXITCODE -ne 0) { throw "Cannot inspect the window encryption key" }
$keyId = (($resourceJson | ConvertFrom-Json).StackResourceSummaries | Where-Object ResourceType -EQ "AWS::KMS::Key").PhysicalResourceId
if (-not $keyId -or @($keyId).Count -ne 1) { throw "The exact window-owned encryption key is required" }
$keyArn = (& aws kms describe-key --key-id $keyId --profile $AwsProfile --region $Region --query KeyMetadata.Arn --output text).Trim()
if ($LASTEXITCODE -ne 0) { throw "Cannot resolve the window encryption key" }
$settingsJson = & aws lambda get-function-configuration --function-name $worklist.ApiFunctionName --profile $AwsProfile --region $Region --query 'Environment.Variables.{Client:COGNITO_CLIENT_ID,Tenant:TENANT_ID,Reporting:SENTRY_DSN_SECRET_ARN}' --output json
if ($LASTEXITCODE -ne 0) { throw "Cannot inspect current API bindings" }
$settings = $settingsJson | ConvertFrom-Json
if ($settings.Client -ne $identity.ClientId -or $settings.Tenant -notmatch '^[0-9a-f-]{36}$') { throw "Existing tenant and identity bindings must agree" }
$revision = (& git -C $repoRoot rev-parse HEAD).Trim()
if ($LASTEXITCODE -ne 0 -or $revision -notmatch '^[0-9a-f]{40}$') { throw "The source revision is required" }
$values = @{
    AWS_PROFILE = $AwsProfile; AWS_REGION = $Region; VERIMED_CELL_ACCOUNT = $account
    VERIMED_API_BUNDLE = $bundle; VERIMED_TENANT_ID = $settings.Tenant
    AUTH_COGNITO_ID = $identity.ClientId; AUTH_COGNITO_ISSUER = $identity.Issuer
    FHIR_ENDPOINT = $window.FhirEndpoint; FHIR_DATASTORE_ARN = $window.FhirArn
    FHIR_KMS_KEY_ARN = $keyArn; VERIMED_FHIR_EXPIRES_AT = $expiry.ToString("o")
    SENTRY_RELEASE = $revision; GOMAXPROCS = "2"; GOMEMLIMIT = "512MiB"
}
$previous = @{}
foreach ($name in $values.Keys) { $previous[$name] = [Environment]::GetEnvironmentVariable($name); [Environment]::SetEnvironmentVariable($name, $values[$name]) }
$output = Join-Path $repoRoot (".phase1-fhir/binding-" + [guid]::NewGuid().ToString("N"))
$reporting = $(if ($settings.Reporting) { "true" } else { "false" })
Push-Location (Join-Path $repoRoot "infra/cdk")
try {
    & node node_modules/typescript/bin/tsc
    if ($LASTEXITCODE -ne 0) { throw "CDK compilation failed" }
    foreach ($target in @("CellFhirImport", "CellWorklist")) {
        $assembly = Join-Path $output $target
        $context = $(if ($target -eq "CellFhirImport") { @("-c", "cellFhirImport=true") } else { @("-c", "cellWorklist=true", "-c", "cellObservability=true", "-c", "cellTracing=true", "-c", "cellErrorReporting=$reporting") })
        & node node_modules/aws-cdk/bin/cdk synth $target --app "node dist/app.js" -c env=dev -c cell=a @context --output $assembly --quiet
        if ($LASTEXITCODE -ne 0) { throw "Security synthesis failed for $target" }
        & node node_modules/aws-cdk/bin/cdk deploy $target --app $assembly --profile $AwsProfile --require-approval never
        if ($LASTEXITCODE -ne 0) { throw "Deployment failed for $target; inspect CloudFormation state" }
    }
    Write-Output ("Existing FHIR window bound without extending its expiry: " + $expiry.ToString("o"))
}
finally {
    Pop-Location
    foreach ($name in $previous.Keys) { [Environment]::SetEnvironmentVariable($name, $previous[$name]) }
}
