param([string]$AwsProfile = "default", [switch]$SynthOnly)
$ErrorActionPreference = "Stop"
$repoRoot = Split-Path -Parent $PSScriptRoot
$account = (& aws sts get-caller-identity --profile $AwsProfile --query Account --output text).Trim()
if ($LASTEXITCODE -ne 0 -or $account -ne "160885292760") { throw "Only the existing authorized dev account is supported" }
$raw = & aws cloudformation describe-stacks --stack-name CellWorklist --profile $AwsProfile --region us-east-1 --output json
if ($LASTEXITCODE -ne 0) { throw "Existing cell metadata is unavailable" }
$stack = ($raw | ConvertFrom-Json).Stacks[0]
$tags = @{}
foreach ($tag in $stack.Tags) { $tags[$tag.Key] = $tag.Value }
if ($stack.StackStatus -notin @("CREATE_COMPLETE", "UPDATE_COMPLETE") -or $tags.Project -ne "verimed" -or $tags.Env -ne "dev" -or $tags.Tenant -ne "a") { throw "A stable tagged dev cell is required" }
$outputs = @{}
foreach ($item in $stack.Outputs) { $outputs[$item.OutputKey] = $item.OutputValue }
if ($outputs.ClusterArn -notlike "arn:aws:rds:us-east-1:${account}:cluster:*") { throw "Unexpected existing cell database scope" }
$clusterName = ($outputs.ClusterArn -split ':')[-1]
$rawCluster = & aws rds describe-db-clusters --db-cluster-identifier $clusterName --profile $AwsProfile --region us-east-1 --output json
if ($LASTEXITCODE -ne 0) { throw "Cannot verify the existing cell encryption key" }
$cluster = ($rawCluster | ConvertFrom-Json).DBClusters[0]
if ($cluster.DBClusterArn -ne $outputs.ClusterArn -or -not $cluster.StorageEncrypted -or $cluster.KmsKeyId -notlike "arn:aws:kms:us-east-1:${account}:key/*") { throw "Cell encryption metadata does not match" }
$rawFunction = & aws lambda get-function-configuration --function-name $outputs.ApiFunctionName --profile $AwsProfile --region us-east-1 --output json
if ($LASTEXITCODE -ne 0) { throw "Cannot verify the configured cell tenant" }
$tenantId = ($rawFunction | ConvertFrom-Json).Environment.Variables.TENANT_ID
if ($tenantId -notmatch '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$') { throw "A deployed cell tenant UUID is required" }
$values = @{AWS_PROFILE = $AwsProfile; AWS_REGION = "us-east-1"; VERIMED_CELL_ACCOUNT = $account; VERIMED_TENANT_ID = $tenantId; VERIMED_INGEST_KEY_ARN = $cluster.KmsKeyId; GOMAXPROCS = "2"; GOMEMLIMIT = "512MiB"}
$previous = @{}
foreach ($name in $values.Keys) { $previous[$name] = [Environment]::GetEnvironmentVariable($name); [Environment]::SetEnvironmentVariable($name, $values[$name]) }
$assembly = Join-Path $repoRoot (".phase2-ingestion/assets-" + [guid]::NewGuid().ToString("N"))
Push-Location $repoRoot
try {
    & node infra/cdk/node_modules/typescript/bin/tsc -p infra/cdk/tsconfig.json
    if ($LASTEXITCODE -ne 0) { throw "Infrastructure compilation failed" }
    & node infra/cdk/node_modules/aws-cdk/bin/cdk synth CellIngestionAssets --app "node infra/cdk/dist/app.js" -c cellIngestionAssets=true -c env=dev -c cell=a --output $assembly --quiet
    if ($LASTEXITCODE -ne 0) { throw "Ingestion storage security synthesis failed" }
    Write-Output "Estimated added fixed compute spend: USD 0. Existing cell CMK reused; S3 storage, requests, access logs and eventual speech/model calls are additional usage charges."
    if (-not $SynthOnly) {
        & node infra/cdk/node_modules/aws-cdk/bin/cdk deploy CellIngestionAssets --app $assembly --profile $AwsProfile --require-approval never
        if ($LASTEXITCODE -ne 0) { throw "Ingestion evidence deployment failed" }
    }
} finally {
    Pop-Location
    foreach ($name in $previous.Keys) { [Environment]::SetEnvironmentVariable($name, $previous[$name]) }
}
