param(
    [Parameter(Mandatory)][string]$BundlePath,
    [Parameter(Mandatory)][string]$CacheMajorVersion,
    [string]$AwsProfile = "default",
    [string]$Region = "us-east-1"
)
$ErrorActionPreference = "Stop"
$repoRoot = Split-Path -Parent $PSScriptRoot
$bundle = (Resolve-Path -LiteralPath $BundlePath).Path
$manifest = Get-Content (Join-Path $bundle "build-manifest.json") -Raw | ConvertFrom-Json
if ($manifest.architecture -ne "x86_64" -or $manifest.runtime -ne "python3.12") { throw "The verified Linux CKS bundle is required" }
foreach ($module in $manifest.modules.PSObject.Properties) {
    $sourceHash = (Get-FileHash -LiteralPath (Join-Path $repoRoot ("services/cks/cks/" + $module.Name)) -Algorithm SHA256).Hash.ToLowerInvariant()
    $bundleHash = (Get-FileHash -LiteralPath (Join-Path $bundle ("cks/" + $module.Name)) -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($sourceHash -ne $module.Value -or $bundleHash -ne $module.Value) { throw "CKS bundle is stale or its integrity check failed" }
}
$account = (& aws sts get-caller-identity --profile $AwsProfile --query Account --output text).Trim()
if ($LASTEXITCODE -ne 0 -or $account -ne "160885292760") { throw "Only the authorized existing dev account is supported" }
function Read-Stack([string]$name) {
    $result = & aws cloudformation describe-stacks --stack-name $name --region $Region --profile $AwsProfile --output json
    if ($LASTEXITCODE -ne 0) { throw "Cannot inspect stack $name" }
    $stack = ($result | ConvertFrom-Json).Stacks[0]
    $tags = @{}
    foreach ($tag in $stack.Tags) { $tags[$tag.Key] = $tag.Value }
    if ($tags.Project -ne "verimed" -or $tags.Env -ne "dev") { throw "Stack $name is not the tagged development project" }
    if ($stack.StackStatus -notin @("CREATE_COMPLETE", "UPDATE_COMPLETE")) { throw "Stack $name is not in a stable completed state" }
    return $stack
}
function Outputs($stack) {
    $result = @{}
    foreach ($item in $stack.Outputs) { $result[$item.OutputKey] = $item.OutputValue }
    return $result
}
$worklist = Read-Stack "CellWorklist"
if (($worklist.Tags | Where-Object Key -EQ "Tenant").Value -ne "a") { throw "The existing dev cell a is required" }
$worklistOutputs = Outputs $worklist
$runtime = & aws lambda get-function-configuration --function-name $worklistOutputs.ApiFunctionName --profile $AwsProfile --region $Region --query 'Environment.Variables.TENANT_ID' --output text
if ($LASTEXITCODE -ne 0 -or $runtime -notmatch '^[0-9a-f-]{36}$') { throw "The existing cell tenant binding is required" }
$enginesJson = & aws elasticache describe-cache-engine-versions --engine valkey --region $Region --profile $AwsProfile --output json
if ($LASTEXITCODE -ne 0) { throw "Cannot verify the regional cache engine catalog" }
$engines = ($enginesJson | ConvertFrom-Json).CacheEngineVersions.EngineVersion
if (-not ($engines | Where-Object { $_.Split('.')[0] -eq $CacheMajorVersion })) { throw "Cache major version is not present in the regional catalog" }
$inventoryJson = & aws cloudformation list-stacks --region $Region --profile $AwsProfile --output json
if ($LASTEXITCODE -ne 0) { throw "Cannot inspect existing deployment state" }
$existingHub = ($inventoryJson | ConvertFrom-Json).StackSummaries | Where-Object { $_.StackName -eq "HubCKS" -and $_.StackStatus -ne "DELETE_COMPLETE" }
$apiId = $null
if ($existingHub) { $apiId = (Outputs (Read-Stack "HubCKS")).ApiId }
$runRoot = Join-Path $repoRoot (".phase1-cks/deploy-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $runRoot -Force | Out-Null
$callersFile = Join-Path $runRoot "callers.json"
$values = @{
    AWS_PROFILE = $AwsProfile; AWS_REGION = $Region
    VERIMED_CELL_ACCOUNT = $account; VERIMED_HUB_ACCOUNT = $account
    VERIMED_CKS_BUNDLE = $bundle; CKS_CACHE_MAJOR_VERSION = $CacheMajorVersion
    VERIMED_CKS_CALLERS_FILE = $callersFile; VERIMED_CKS_API_ID = $apiId
    GOMAXPROCS = "2"; GOMEMLIMIT = "512MiB"
}
$previous = @{}
foreach ($name in $values.Keys) { $previous[$name] = [Environment]::GetEnvironmentVariable($name); [Environment]::SetEnvironmentVariable($name, $values[$name]) }
Push-Location (Join-Path $repoRoot "infra/cdk")
try {
    & node node_modules/typescript/bin/tsc
    if ($LASTEXITCODE -ne 0) { throw "CDK compilation failed" }
    function Deploy-Target([string]$target, [string]$contextName, [string]$suffix) {
        $assembly = Join-Path $runRoot $suffix
        & node node_modules/aws-cdk/bin/cdk synth $target --app "node dist/app.js" -c env=dev -c cell=a -c singleAccountDev=true -c "$contextName=true" --output $assembly --quiet
        if ($LASTEXITCODE -ne 0) { throw "CDK security synthesis failed for $target" }
        & node node_modules/aws-cdk/bin/cdk deploy $target --app $assembly --require-approval never --profile $AwsProfile
        if ($LASTEXITCODE -ne 0) { throw "Deployment failed for $target; inspect CloudFormation state" }
    }
    # When a hub already exists, preserve its binding rather than reverting to deny-all bootstrap.
    Deploy-Target "CellCksAccess" "cellCksAccess" "access"
    $access = Outputs (Read-Stack "CellCksAccess")
    $callers = @(@{ roleArn = $access.CallerRoleArn; tenantId = $runtime.Trim(); endpointIds = @($access.EndpointId); operations = @("normalize", "classes", "labels") })
    ConvertTo-Json -InputObject $callers -Depth 5 | Set-Content -LiteralPath $callersFile -Encoding utf8
    Deploy-Target "HubCKS" "hubCks" "hub"
    $hub = Outputs (Read-Stack "HubCKS")
    $env:VERIMED_CKS_API_ID = $hub.ApiId
    Deploy-Target "CellCksAccess" "cellCksAccess" "binding"
    Write-Output "Private CKS is bound inside the existing dev account. Cross-account isolation is not verified."
}
finally {
    Pop-Location
    foreach ($name in $previous.Keys) { [Environment]::SetEnvironmentVariable($name, $previous[$name]) }
}
