param(
    [Parameter(Mandatory = $true)][ValidateSet(1, 2)][int]$Phase,
    [ValidateRange(0, 65535)][int]$Port = 0,
    [switch]$NoBrowser
)

$ErrorActionPreference = 'Stop'
$projectPath = Split-Path -Parent $PSScriptRoot
$defaultPort = if ($Phase -eq 1) { 5181 } else { 5180 }
if ($Port -eq 0) { $Port = $defaultPort }
$viewerPath = Join-Path $projectPath '.ua\viewer\bin\viewer.mjs'
$viewerRoot = if ($Phase -eq 1) { Join-Path $projectPath '.ua\compare\phase-1' } else { $projectPath }
$wantedGraph = if ($Phase -eq 1) {
    Join-Path $projectPath '.ua\snapshots\phase-1\knowledge-graph.json'
} else {
    Join-Path $projectPath '.ua\knowledge-graph.json'
}
$graphPath = Join-Path $viewerRoot '.ua\knowledge-graph.json'
$stateDir = Join-Path $projectPath '.ua\launchers'
$stateBase = Join-Path $stateDir ("phase-{0}-{1}" -f $Phase, $Port)
$urlFile = $stateBase + '.url'
$outFile = $stateBase + '.stdout.log'
$errFile = $stateBase + '.stderr.log'
$pidFile = $stateBase + '.pid'
$legacyUrlFile = Join-Path $projectPath ('.ua\dashboard-phase{0}.url' -f $Phase)
$startedProcess = $null

function Test-DashboardUrl([string]$Value, [string]$Commit, [int]$NodeCount) {
    try {
        $uri = [Uri]$Value
        if (-not $uri.IsAbsoluteUri -or $uri.Scheme -ne 'http' -or
            $uri.Host -ne '127.0.0.1' -or $uri.Port -ne $Port -or
            $uri.AbsolutePath -ne '/' -or $uri.Query -notmatch '^\?token=[a-zA-Z0-9_-]+$') { return $false }
        $graphUrl = $uri.GetLeftPart([UriPartial]::Authority) + '/knowledge-graph.json' + $uri.Query
        $graph = Invoke-RestMethod -Uri $graphUrl -TimeoutSec 2 -ErrorAction Stop
        return $graph.project.gitCommitHash -eq $Commit -and @($graph.nodes).Count -eq $NodeCount
    } catch { return $false }
}

try {
    foreach ($required in @($viewerPath, $wantedGraph, $graphPath)) {
        if (-not (Test-Path -LiteralPath $required -PathType Leaf)) { throw "Thieu du lieu KG: $required" }
    }
    $wanted = Get-Content -LiteralPath $wantedGraph -Raw -Encoding UTF8 | ConvertFrom-Json
    $actual = Get-Content -LiteralPath $graphPath -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($actual.project.gitCommitHash -ne $wanted.project.gitCommitHash) {
        throw 'KG va thu muc nguon khong cung phien ban.'
    }
    New-Item -ItemType Directory -Path $stateDir -Force | Out-Null
    $dashboardUrl = $null
    foreach ($candidateFile in @($urlFile, $legacyUrlFile)) {
        if (Test-Path -LiteralPath $candidateFile -PathType Leaf) {
            $candidate = (Get-Content -LiteralPath $candidateFile -Raw -Encoding UTF8).Trim()
            if (Test-DashboardUrl $candidate $wanted.project.gitCommitHash @($wanted.nodes).Count) {
                $dashboardUrl = $candidate
                break
            }
        }
    }
    if (-not $dashboardUrl) {
        $node = Get-Command node.exe -ErrorAction SilentlyContinue
        if (-not $node) { throw 'Can cai Node.js de mo dashboard KG.' }
        $rootArg = if ($Phase -eq 1) { '.ua/compare/phase-1' } else { '.' }
        $oldCeiling = [Environment]::GetEnvironmentVariable('GIT_CEILING_DIRECTORIES', 'Process')
        try {
            if ($Phase -eq 1) { [Environment]::SetEnvironmentVariable('GIT_CEILING_DIRECTORIES', $projectPath, 'Process') }
            $startedProcess = Start-Process -FilePath $node.Source -ArgumentList @(
                '.ua/viewer/bin/viewer.mjs', $rootArg, '--port', [string]$Port, '--no-open'
            ) -WorkingDirectory $projectPath -WindowStyle Hidden -RedirectStandardOutput $outFile -RedirectStandardError $errFile -PassThru
        } finally {
            [Environment]::SetEnvironmentVariable('GIT_CEILING_DIRECTORIES', $oldCeiling, 'Process')
        }
        $deadline = [DateTime]::UtcNow.AddSeconds(12)
        while ([DateTime]::UtcNow -lt $deadline) {
            if (Test-Path -LiteralPath $outFile) {
                $log = Get-Content -LiteralPath $outFile -Raw -Encoding UTF8
                if ($log -match ('http://127\.0\.0\.1:' + $Port + '/\?token=[a-zA-Z0-9_-]+')) {
                    $candidate = $Matches[0]
                    if (Test-DashboardUrl $candidate $wanted.project.gitCommitHash @($wanted.nodes).Count) {
                        $dashboardUrl = $candidate
                        break
                    }
                }
            }
            if ($startedProcess.HasExited) { break }
            Start-Sleep -Milliseconds 200
        }
        if (-not $dashboardUrl) {
            $detail = if (Test-Path -LiteralPath $errFile) { Get-Content -LiteralPath $errFile -Raw -Encoding UTF8 } else { '' }
            if (-not $startedProcess.HasExited) { $startedProcess.Kill() }
            throw "Khong khoi dong duoc KG Pha $Phase tren cong $Port. $detail"
        }
        $startedProcess.Id | Set-Content -LiteralPath $pidFile -Encoding UTF8
    }
    $dashboardUrl | Set-Content -LiteralPath $urlFile -Encoding UTF8
    if ($Port -eq $defaultPort) { $dashboardUrl | Set-Content -LiteralPath $legacyUrlFile -Encoding UTF8 }
    if (-not $NoBrowser) { Start-Process -FilePath $dashboardUrl | Out-Null }
    [pscustomobject]@{
        Phase = $Phase
        Url = $dashboardUrl
        Started = ($null -ne $startedProcess)
        ProcessId = if ($startedProcess) { $startedProcess.Id } else { $null }
    }
} catch {
    Write-Host ("Khong mo duoc dashboard: " + $_.Exception.Message) -ForegroundColor Red
    exit 1
}
