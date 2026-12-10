param([switch]$IncludeSimulator)
$ErrorActionPreference = "Stop"
$repoRoot = Split-Path -Parent $PSScriptRoot
Push-Location $repoRoot
try {
    $buildRoot = Join-Path $repoRoot (".phase1-api/" + [guid]::NewGuid().ToString("N"))
    $bundle = Join-Path $buildRoot "bundle"
    New-Item -ItemType Directory -Path $bundle -Force | Out-Null
    $requirements = Join-Path $buildRoot "requirements.txt"
    $packages = @("--package", "verimed-api")
    if ($IncludeSimulator) { $packages += @("--package", "verimed-simulator") }
    & uv export --locked @packages --no-dev --no-emit-workspace --format requirements.txt --no-header --no-annotate --output-file $requirements | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Pinned API dependency export failed" }
    & uv pip install --python-version 3.12 --python-platform aarch64-manylinux_2_28 --only-binary :all: --require-hashes --no-deps --target $bundle --requirements $requirements
    if ($LASTEXITCODE -ne 0) { throw "Linux ARM API wheel installation failed" }
    $target = Join-Path $bundle "app"
    New-Item -ItemType Directory -Path $target -Force | Out-Null
    Get-ChildItem -LiteralPath (Join-Path $repoRoot "services/api/app") -Filter "*.py" -File -Recurse | ForEach-Object {
        $relative = [IO.Path]::GetRelativePath((Join-Path $repoRoot "services/api/app"), $_.FullName)
        $destination = Join-Path $target $relative
        New-Item -ItemType Directory -Path (Split-Path -Parent $destination) -Force | Out-Null
        Copy-Item -LiteralPath $_.FullName -Destination $destination
    }
    $migrationTarget = Join-Path $bundle "migrations"
    New-Item -ItemType Directory -Path $migrationTarget -Force | Out-Null
    Get-ChildItem -LiteralPath (Join-Path $repoRoot "services/api/migrations") -Filter "*.sql" -File | ForEach-Object {
        Copy-Item -LiteralPath $_.FullName -Destination $migrationTarget
    }
    if (Get-ChildItem -LiteralPath $bundle -Filter "*.pyd" -File -Recurse) { throw "Windows native extension found in Linux bundle" }
    $manifest = [ordered]@{
        runtime = "python3.12"
        architecture = "arm64"
        platform = "manylinux_2_28"
        builtAt = [DateTimeOffset]::UtcNow.ToString("o")
        requirementsSha256 = (Get-FileHash -LiteralPath $requirements -Algorithm SHA256).Hash.ToLowerInvariant()
        modules = @{}
    }
    Get-ChildItem -LiteralPath $target -Filter "*.py" -File -Recurse | ForEach-Object {
        $relative = [IO.Path]::GetRelativePath($target, $_.FullName).Replace("\", "/")
        $manifest.modules[$relative] = (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
    }
    if ($IncludeSimulator) {
        $simulatorTarget = Join-Path $bundle "simulator"
        New-Item -ItemType Directory -Path $simulatorTarget -Force | Out-Null
        $manifest.simulator_modules = @{}
        Get-ChildItem -LiteralPath (Join-Path $repoRoot "services/simulator/simulator") -Filter "*.py" -File | ForEach-Object {
            Copy-Item -LiteralPath $_.FullName -Destination $simulatorTarget
            $manifest.simulator_modules[$_.Name] = (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
        }
    }
    $manifest | ConvertTo-Json -Depth 4 | Set-Content (Join-Path $bundle "build-manifest.json") -Encoding utf8
    Write-Output "API Linux ARM bundle: $bundle"
}
finally { Pop-Location }
