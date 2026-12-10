param(
    [string]$AwsProfile = "default",
    [string]$SourceFile = ".phase2-ingestion/model-source.json",
    [switch]$SynthOnly
)
$ErrorActionPreference = "Stop"
$repoRoot = Split-Path -Parent $PSScriptRoot
$account = (& aws sts get-caller-identity --profile $AwsProfile --query Account --output text).Trim()
if ($LASTEXITCODE -ne 0 -or $account -ne "160885292760") { throw "Only the existing authorized dev account is supported" }
$sourceConfig = Get-Content -LiteralPath $SourceFile -Raw | ConvertFrom-Json
$sourceArn = $sourceConfig.copy_from
if ($sourceArn -notlike "arn:aws:bedrock:us-east-1:${account}:inference-profile/*") { throw "The configured source must belong to this dev account/region" }
$rawProfile = & aws bedrock get-inference-profile --inference-profile-identifier $sourceArn --profile $AwsProfile --region us-east-1 --output json
if ($LASTEXITCODE -ne 0) { throw "Cannot verify the live model source" }
$profile = $rawProfile | ConvertFrom-Json
if ($profile.inferenceProfileArn -ne $sourceArn -or $profile.status -ne "ACTIVE" -or $profile.type -ne "SYSTEM_DEFINED") { throw "An active catalog-verified system profile is required" }
$values = @{AWS_PROFILE = $AwsProfile; AWS_REGION = "us-east-1"; VERIMED_CELL_ACCOUNT = $account; VERIMED_GENERATOR_SOURCE_PROFILE_ARN = $sourceArn; GOMAXPROCS = "2"; GOMEMLIMIT = "512MiB"}
$previous = @{}
foreach ($name in $values.Keys) { $previous[$name] = [Environment]::GetEnvironmentVariable($name); [Environment]::SetEnvironmentVariable($name, $values[$name]) }
$assembly = Join-Path $repoRoot (".phase2-ingestion/models-" + [guid]::NewGuid().ToString("N"))
Push-Location $repoRoot
try {
    & node infra/cdk/node_modules/typescript/bin/tsc -p infra/cdk/tsconfig.json
    if ($LASTEXITCODE -ne 0) { throw "Infrastructure compilation failed" }
    & node infra/cdk/node_modules/aws-cdk/bin/cdk synth CellGeneratorModels --app "node infra/cdk/dist/app.js" -c cellGeneratorModels=true -c env=dev -c cell=a --output $assembly --quiet
    if ($LASTEXITCODE -ne 0) { throw "Generator model security synthesis failed" }
    if (-not $SynthOnly) {
        & node infra/cdk/node_modules/aws-cdk/bin/cdk deploy CellGeneratorModels --app $assembly --profile $AwsProfile --require-approval never
        if ($LASTEXITCODE -ne 0) { throw "Generator model configuration deployment failed" }
        $rawOutputs = & aws cloudformation describe-stacks --stack-name CellGeneratorModels --profile $AwsProfile --region us-east-1 --output json
        if ($LASTEXITCODE -ne 0) { throw "Cannot confirm generator configuration outputs" }
        $bindings = @{}
        foreach ($item in ($rawOutputs | ConvertFrom-Json).Stacks[0].Outputs) { $bindings[$item.OutputKey] = $item.OutputValue }
        $bindings | ConvertTo-Json | Set-Content (Join-Path $repoRoot ".phase2-ingestion/generator-bindings.json") -Encoding utf8
        Write-Output "Tenant-tagged generator inference profile and versioned guardrail configured. Inference and guardrail evaluation are billed when invoked."
    }
} finally {
    Pop-Location
    foreach ($name in $previous.Keys) { [Environment]::SetEnvironmentVariable($name, $previous[$name]) }
}
