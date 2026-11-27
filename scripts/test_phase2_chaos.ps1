param(
    [string]$NginxUrl = "http://localhost:5173",
    [string]$BackendUrl = "http://localhost:8080",
    [ValidateSet("backend-replica", "backend")]
    [string]$FailoverService = "backend-replica",
    [ValidateSet("all", "failover", "worker")]
    [string]$Test = "all",
    [int]$WorkerAuctionCount = 30,
    [int]$EndAfterSeconds = 7,
    [int]$KillRestartDelaySeconds = 3,
    [int]$LeaseRecoveryTimeoutSeconds = 95,
    [int]$HealthWaitTimeoutSeconds = 90,
    [int]$SseEventTimeoutSeconds = 15
)

$ErrorActionPreference = "Stop"

if ($WorkerAuctionCount -lt 2 -or ($WorkerAuctionCount % 2) -ne 0) {
    throw "WorkerAuctionCount must be a positive even integer (got $WorkerAuctionCount)."
}

$repoRoot = Split-Path -Parent $PSScriptRoot
$composeFile = Join-Path $repoRoot "docker-compose.yml"
if (-not (Test-Path -LiteralPath $composeFile)) {
    throw "docker-compose.yml not found at $composeFile"
}

$stepResults = New-Object System.Collections.Generic.List[hashtable]
$disruptedServices = New-Object System.Collections.Generic.HashSet[string]
$activeSseListener = $null

function Write-StepResult {
    param(
        [string]$Name,
        [bool]$Passed,
        [string]$Detail
    )
    $tag = if ($Passed) { "[PASS]" } else { "[FAIL]" }
    $color = if ($Passed) { "Green" } else { "Red" }
    Write-Host "$tag $Name - $Detail" -ForegroundColor $color
    $null = $stepResults.Add(@{
        Name   = $Name
        Passed = $Passed
        Detail = $Detail
    })
}

function Invoke-DockerCommand {
    param([string[]]$Arguments)
    $prevPref = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $output = & docker @Arguments 2>&1 | Out-String
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $prevPref
    }
    return @{
        ExitCode = $code
        Output   = $output.Trim()
    }
}

function Invoke-Compose {
    param([string[]]$Arguments)
    $allArgs = @("compose", "-f", $composeFile) + $Arguments
    $res = Invoke-DockerCommand -Arguments $allArgs
    if ($res.ExitCode -ne 0) {
        throw "docker $($allArgs -join ' ') failed (exit $($res.ExitCode)): $($res.Output)"
    }
    return $res.Output
}

function Get-ServiceContainerId {
    param([string]$Service)
    $cid = Invoke-Compose -Arguments @("ps", "-q", $Service)
    if ([string]::IsNullOrWhiteSpace($cid)) {
        throw "Container for service '$Service' was not found. Start the stack first with 'docker compose up -d'."
    }
    return ($cid -split "`r?`n")[0].Trim()
}

function Wait-ContainerHealthy {
    param(
        [string]$Service,
        [int]$TimeoutSeconds
    )
    $deadline = [DateTimeOffset]::UtcNow.AddSeconds($TimeoutSeconds)
    $lastState = "unknown"
    while ([DateTimeOffset]::UtcNow -lt $deadline) {
        $cid = Get-ServiceContainerId -Service $Service
        $insp = Invoke-DockerCommand -Arguments @(
            "inspect",
            "--format",
            "{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}",
            $cid
        )
        if ($insp.ExitCode -eq 0) {
            $lastState = $insp.Output
            if ($lastState -eq "healthy" -or $lastState -eq "running") {
                return $lastState
            }
            if ($lastState -eq "exited" -or $lastState -eq "dead") {
                throw "Service '$Service' entered terminal state '$lastState'."
            }
        }
        Start-Sleep -Seconds 1
    }
    throw "Timed out after ${TimeoutSeconds}s waiting for '$Service' to become healthy (last state: $lastState)."
}

function Assert-StackHealthy {
    param([string[]]$Services)
    $daemonCheck = Invoke-DockerCommand -Arguments @("info", "--format", "{{.ServerVersion}}")
    if ($daemonCheck.ExitCode -ne 0) {
        throw "Docker daemon is not reachable: $($daemonCheck.Output)"
    }
    foreach ($svc in $Services) {
        $null = Wait-ContainerHealthy -Service $svc -TimeoutSeconds $HealthWaitTimeoutSeconds
    }
}

function Invoke-ApiRequest {
    param(
        [string]$BaseUrl,
        [string]$Method,
        [string]$Path,
        $Body = $null,
        [string]$Token = ""
    )
    $uri = $BaseUrl.TrimEnd("/") + $Path
    $headers = @{}
    if (-not [string]::IsNullOrEmpty($Token)) {
        $headers["Authorization"] = "Bearer $Token"
    }
    $params = @{
        Method          = $Method
        Uri             = $uri
        Headers         = $headers
        TimeoutSec      = 15
        UseBasicParsing = $true
    }
    if ($null -ne $Body) {
        $params["ContentType"] = "application/json"
        $params["Body"] = ConvertTo-Json -InputObject $Body -Depth 8 -Compress
    }
    try {
        $resp = Invoke-WebRequest @params
        $parsed = $null
        if (-not [string]::IsNullOrWhiteSpace($resp.Content)) {
            try { $parsed = $resp.Content | ConvertFrom-Json } catch { $parsed = $null }
        }
        return @{
            Status = [int]$resp.StatusCode
            Body   = $parsed
            Raw    = [string]$resp.Content
        }
    } catch {
        $ex = $_.Exception
        $status = 0
        $raw = $_.Exception.Message
        if ($ex.PSObject.Properties["Response"] -and $null -ne $ex.Response) {
            $respObj = $ex.Response
            try { $status = [int]$respObj.StatusCode } catch { $status = 0 }
            if ($respObj -is [System.Net.HttpWebResponse]) {
                try {
                    $stream = $respObj.GetResponseStream()
                    if ($null -ne $stream) {
                        $reader = New-Object System.IO.StreamReader($stream)
                        $raw = $reader.ReadToEnd()
                        $reader.Dispose()
                    }
                } catch {}
            }
        }
        $parsed = $null
        if (-not [string]::IsNullOrWhiteSpace($raw)) {
            try { $parsed = $raw | ConvertFrom-Json } catch { $parsed = $null }
        }
        return @{
            Status = $status
            Body   = $parsed
            Raw    = $raw
        }
    }
}

function Require-ApiRequest {
    param(
        [string]$BaseUrl,
        [string]$Method,
        [string]$Path,
        $Body = $null,
        [string]$Token = "",
        [int]$ExpectedStatus = 200
    )
    $res = Invoke-ApiRequest -BaseUrl $BaseUrl -Method $Method -Path $Path -Body $Body -Token $Token
    if ($res.Status -ne $ExpectedStatus) {
        throw "HTTP $Method $BaseUrl$Path returned $($res.Status), expected $ExpectedStatus ($($res.Raw))"
    }
    return $res
}

function New-SeedAccounts {
    param([string]$SeedBaseUrl)
    $suffix = [Guid]::NewGuid().ToString("N").Substring(0, 8)
    $password = "ChaosTest123!"
    $accounts = @{}
    foreach ($role in @("seller", "bidder")) {
        $username = "chaos_${suffix}_${role}"
        $reg = Require-ApiRequest -BaseUrl $SeedBaseUrl -Method "POST" -Path "/api/auth/register" -Body @{
            username = $username
            email    = "${username}@chaos.local"
            password = $password
        } -ExpectedStatus 201
        $login = Require-ApiRequest -BaseUrl $SeedBaseUrl -Method "POST" -Path "/api/auth/login" -Body @{
            login    = $username
            password = $password
        } -ExpectedStatus 200
        $accounts[$role] = @{
            Id       = $reg.Body.id
            Username = $username
            Token    = [string]$login.Body.accessToken
        }
    }
    return $accounts
}

function Start-SseListener {
    param([string]$SseUrl)
    $state = [hashtable]::Synchronized(@{
        Stop           = [System.Threading.ManualResetEventSlim]::new($false)
        Events         = [System.Collections.Concurrent.ConcurrentQueue[hashtable]]::new()
        ConnectCount   = 0
        ActiveResponse = $null
        LastError      = ""
    })
    $runspace = [System.Management.Automation.Runspaces.RunspaceFactory]::CreateRunspace()
    $runspace.Open()
    $ps = [powershell]::Create()
    $ps.Runspace = $runspace
    $null = $ps.AddScript({
        param($SseUrl, $State)
        while (-not $State.Stop.IsSet) {
            $resp = $null
            $reader = $null
            try {
                $req = [System.Net.HttpWebRequest]::Create($SseUrl)
                $req.Method = "GET"
                $req.Accept = "text/event-stream"
                $req.Timeout = 10000
                $req.ReadWriteTimeout = 30000
                $req.KeepAlive = $true
                $resp = [System.Net.HttpWebResponse]$req.GetResponse()
                $State.ActiveResponse = $resp
                if ([int]$resp.StatusCode -eq 200) {
                    $State.ConnectCount = [int]$State.ConnectCount + 1
                    $reader = New-Object System.IO.StreamReader($resp.GetResponseStream(), [System.Text.Encoding]::UTF8)
                    $eventName = "message"
                    $dataLines = New-Object System.Collections.Generic.List[string]
                    while (-not $State.Stop.IsSet) {
                        $line = $reader.ReadLine()
                        if ($null -eq $line) { break }
                        if ($line -eq "") {
                            if ($dataLines.Count -gt 0) {
                                $rawData = ($dataLines -join "`n")
                                $parsed = $rawData
                                try { $parsed = $rawData | ConvertFrom-Json } catch {}
                                $State.Events.Enqueue(@{
                                    Event      = $eventName
                                    Data       = $parsed
                                    ReceivedAt = [DateTimeOffset]::UtcNow
                                })
                            }
                            $eventName = "message"
                            $dataLines.Clear()
                            continue
                        }
                        if ($line.StartsWith(":")) { continue }
                        $colonIdx = $line.IndexOf(":")
                        if ($colonIdx -ge 0) {
                            $field = $line.Substring(0, $colonIdx)
                            $val = $line.Substring($colonIdx + 1)
                            if ($val.StartsWith(" ")) { $val = $val.Substring(1) }
                            if ($field -eq "event") { $eventName = $val }
                            elseif ($field -eq "data") { $dataLines.Add($val) }
                        }
                    }
                }
            } catch {
                $State.LastError = $_.Exception.Message
            } finally {
                $State.ActiveResponse = $null
                if ($null -ne $reader) { try { $reader.Dispose() } catch {} }
                if ($null -ne $resp) { try { $resp.Close() } catch {} }
            }
            if (-not $State.Stop.IsSet) {
                Start-Sleep -Milliseconds 300
            }
        }
    }).AddArgument($SseUrl).AddArgument($state)
    $async = $ps.BeginInvoke()
    return @{
        State    = $state
        PowerShell = $ps
        Runspace = $runspace
        Async    = $async
    }
}

function Wait-SseEvent {
    param(
        $Listener,
        [string]$EventName,
        [string]$AuctionId = "",
        [DateTimeOffset]$AfterUtc = [DateTimeOffset]::MinValue,
        [int]$TimeoutSeconds = 15
    )
    $deadline = [DateTimeOffset]::UtcNow.AddSeconds($TimeoutSeconds)
    while ([DateTimeOffset]::UtcNow -lt $deadline) {
        $snapshot = $Listener.State.Events.ToArray()
        foreach ($ev in $snapshot) {
            if ($ev.ReceivedAt -lt $AfterUtc) { continue }
            if ($ev.Event -ne $EventName) { continue }
            if ([string]::IsNullOrEmpty($AuctionId)) {
                return $ev
            }
            if ($null -ne $ev.Data -and $ev.Data.PSObject.Properties["auctionId"]) {
                if ([string]$ev.Data.auctionId -eq $AuctionId) {
                    return $ev
                }
            }
        }
        Start-Sleep -Milliseconds 100
    }
    return $null
}

function Stop-SseListener {
    param($Listener)
    if ($null -eq $Listener) { return }
    try { $Listener.State.Stop.Set() } catch {}
    $resp = $Listener.State.ActiveResponse
    if ($null -ne $resp) {
        try { $resp.Close() } catch {}
    }
    try { $Listener.PowerShell.Stop() } catch {}
    try { $Listener.PowerShell.Dispose() } catch {}
    try { $Listener.Runspace.Close(); $Listener.Runspace.Dispose() } catch {}
}

function Run-Test1Failover {
    Write-Host "`n=== Test 1: API Replica Failover & Cross-Instance SSE ===" -ForegroundColor Cyan
    $accounts = New-SeedAccounts -SeedBaseUrl $BackendUrl

    $listener = Start-SseListener -SseUrl ($NginxUrl.TrimEnd("/") + "/api/events")
    $script:activeSseListener = $listener
    try {
        $initialResync = Wait-SseEvent -Listener $listener -EventName "resync" -TimeoutSeconds $SseEventTimeoutSeconds
        $initDetail = if ($null -ne $initialResync) { "Received initial resync on /api/events" } else { "Timed out waiting for initial resync ($($listener.State.LastError))" }
        Write-StepResult -Name "Test1.1_SseConnectedViaNginx" -Passed ($null -ne $initialResync) -Detail $initDetail

        Write-Host "Stopping service '$FailoverService'..." -ForegroundColor Yellow
        $null = Invoke-Compose -Arguments @("stop", $FailoverService)
        $null = $disruptedServices.Add($FailoverService)

        $probeStatuses = New-Object System.Collections.Generic.List[int]
        for ($i = 0; $i -lt 3; $i++) {
            $probe = Invoke-ApiRequest -BaseUrl $NginxUrl -Method "GET" -Path "/api/auctions?size=1"
            $probeStatuses.Add($probe.Status)
        }
        $all200 = (@($probeStatuses | Where-Object { $_ -eq 200 }).Count -eq 3)
        Write-StepResult -Name "Test1.2_NginxFailoverProbes" -Passed $all200 -Detail "Stopped $FailoverService; 3 GET /api/auctions?size=1 statuses=[$($probeStatuses -join ', ')]"

        $now = [DateTimeOffset]::UtcNow
        $createRes = Invoke-ApiRequest -BaseUrl $NginxUrl -Method "POST" -Path "/api/auctions" -Body @{
            name           = "ChaosFailover_$(Get-Date -Format 'HHmmss')"
            description    = "Failover and SSE delivery check"
            condition      = "NEW"
            imageUrl       = $null
            startingPrice  = 100
            minimumBidStep = 10
            startingTime   = $now.AddSeconds(-5).ToString("o")
            endingTime     = $now.AddMinutes(10).ToString("o")
        } -Token $accounts.seller.Token

        $createOk = ($createRes.Status -eq 201 -and $null -ne $createRes.Body -and $null -ne $createRes.Body.id)
        Write-StepResult -Name "Test1.3_CreateAuctionDuringFailover" -Passed $createOk -Detail "POST $NginxUrl/api/auctions -> HTTP $($createRes.Status)"

        if ($createOk) {
            $auctionId = [string]$createRes.Body.id
            $beforeBidUtc = [DateTimeOffset]::UtcNow
            $bidRes = Invoke-ApiRequest -BaseUrl $NginxUrl -Method "POST" -Path "/api/auctions/$auctionId/bids" -Body @{
                amount = 100
            } -Token $accounts.bidder.Token
            $bidOk = ($bidRes.Status -eq 201)
            Write-StepResult -Name "Test1.4_PlaceBidDuringFailover" -Passed $bidOk -Detail "POST $NginxUrl/api/auctions/$auctionId/bids -> HTTP $($bidRes.Status)"

            $sseMatch = Wait-SseEvent -Listener $listener -EventName "auction-changed" -AuctionId $auctionId -AfterUtc $beforeBidUtc -TimeoutSeconds $SseEventTimeoutSeconds
            $sseDetail = if ($null -ne $sseMatch) {
                "Received auction-changed for auctionId=$auctionId via surviving API (connectCount=$($listener.State.ConnectCount))"
            } else {
                "Did not receive auction-changed for auctionId=$auctionId within ${SseEventTimeoutSeconds}s"
            }
            Write-StepResult -Name "Test1.5_CrossInstanceSseDelivery" -Passed ($null -ne $sseMatch) -Detail $sseDetail
        } else {
            Write-StepResult -Name "Test1.4_PlaceBidDuringFailover" -Passed $false -Detail "Skipped because auction creation failed"
            Write-StepResult -Name "Test1.5_CrossInstanceSseDelivery" -Passed $false -Detail "Skipped because auction creation failed"
        }

        Write-Host "Restarting service '$FailoverService'..." -ForegroundColor Yellow
        $null = Invoke-Compose -Arguments @("start", $FailoverService)
        $restoredState = Wait-ContainerHealthy -Service $FailoverService -TimeoutSeconds $HealthWaitTimeoutSeconds
        $null = $disruptedServices.Remove($FailoverService)
        Write-StepResult -Name "Test1.6_ReplicaRestoredHealthy" -Passed ($restoredState -eq "healthy") -Detail "$FailoverService state=$restoredState"
    } finally {
        Stop-SseListener -Listener $listener
        $script:activeSseListener = $null
    }
}

function Run-Test2WorkerCrash {
    Write-Host "`n=== Test 2: Worker Crash & Lease Recovery (SKIP LOCKED + 60s Lease) ===" -ForegroundColor Cyan
    $accounts = New-SeedAccounts -SeedBaseUrl $BackendUrl
    $half = [int]($WorkerAuctionCount / 2)

    $now = [DateTimeOffset]::UtcNow
    $targetEnd = $now.AddSeconds($EndAfterSeconds)
    $startTimeIso = $now.AddSeconds(-10).ToString("o")
    $endTimeIso = $targetEnd.ToString("o")

    $withBidIds = New-Object System.Collections.Generic.List[string]
    $noBidIds = New-Object System.Collections.Generic.List[string]

    for ($i = 0; $i -lt $WorkerAuctionCount; $i++) {
        $created = Require-ApiRequest -BaseUrl $BackendUrl -Method "POST" -Path "/api/auctions" -Body @{
            name           = "ChaosWorker_${i}_$(Get-Date -Format 'HHmmss')"
            description    = "Worker crash lease recovery check"
            condition      = "USED"
            imageUrl       = $null
            startingPrice  = 100
            minimumBidStep = 10
            startingTime   = $startTimeIso
            endingTime     = $endTimeIso
        } -Token $accounts.seller.Token -ExpectedStatus 201
        $aid = [string]$created.Body.id
        if ($i -lt $half) {
            $null = Require-ApiRequest -BaseUrl $BackendUrl -Method "POST" -Path "/api/auctions/$aid/bids" -Body @{
                amount = 100
            } -Token $accounts.bidder.Token -ExpectedStatus 201
            $withBidIds.Add($aid)
        } else {
            $noBidIds.Add($aid)
        }
    }

    $setupFinished = [DateTimeOffset]::UtcNow
    $remainingSec = [Math]::Round(($targetEnd - $setupFinished).TotalSeconds, 2)
    $seededBeforeEnd = ($setupFinished -lt $targetEnd)
    Write-StepResult -Name "Test2.1_SeededAuctionsBeforeDeadline" -Passed $seededBeforeEnd -Detail "Created $WorkerAuctionCount auctions ($half with bid, $half without bid); remainingUntilEnd=${remainingSec}s"
    if (-not $seededBeforeEnd) {
        throw "Seeding took longer than EndAfterSeconds=$EndAfterSeconds; re-run with a larger -EndAfterSeconds."
    }

    while ([DateTimeOffset]::UtcNow -lt $targetEnd) {
        Start-Sleep -Milliseconds 100
    }
    # Allow ~150ms into the worker's 500ms tick so batch claiming is actively underway before SIGKILL.
    Start-Sleep -Milliseconds 150

    Write-Host "Killing 'worker' container mid-batch (docker compose kill worker)..." -ForegroundColor Yellow
    $null = Invoke-Compose -Arguments @("kill", "worker")
    $null = $disruptedServices.Add("worker")
    Write-StepResult -Name "Test2.2_WorkerKilledAtDeadline" -Passed $true -Detail "Killed worker container; sleeping ${KillRestartDelaySeconds}s"

    Start-Sleep -Seconds $KillRestartDelaySeconds

    Write-Host "Starting 'worker' container..." -ForegroundColor Yellow
    $null = Invoke-Compose -Arguments @("start", "worker")
    $workerHealth = Wait-ContainerHealthy -Service "worker" -TimeoutSeconds $HealthWaitTimeoutSeconds
    $null = $disruptedServices.Remove("worker")
    Write-StepResult -Name "Test2.3_WorkerRestartedHealthy" -Passed ($workerHealth -eq "healthy") -Detail "worker state=$workerHealth"

    $allIds = @($withBidIds) + @($noBidIds)
    $finalStates = @{}
    $pollDeadline = [DateTimeOffset]::UtcNow.AddSeconds($LeaseRecoveryTimeoutSeconds)
    Write-Host "Waiting up to ${LeaseRecoveryTimeoutSeconds}s for all $WorkerAuctionCount auctions to finalize (including any 60s lease expiry)..." -ForegroundColor Yellow
    while ([DateTimeOffset]::UtcNow -lt $pollDeadline) {
        $pending = 0
        foreach ($aid in $allIds) {
            if ($finalStates.ContainsKey($aid) -and ($finalStates[$aid].status -in @("ENDED", "FAILED"))) {
                continue
            }
            $res = Require-ApiRequest -BaseUrl $BackendUrl -Method "GET" -Path "/api/auctions/$aid" -ExpectedStatus 200
            $finalStates[$aid] = $res.Body
            if ($res.Body.status -notin @("ENDED", "FAILED")) {
                $pending++
            }
        }
        if ($pending -eq 0) { break }
        Start-Sleep -Seconds 2
    }

    $missedEnd = 0
    $endedCorrect = 0
    $failedCorrect = 0
    $duplicateOrCorrupt = 0
    $auditIssues = New-Object System.Collections.Generic.List[string]

    foreach ($aid in $withBidIds) {
        $st = $finalStates[$aid]
        if ($st.status -ne "ENDED") {
            if ($st.status -in @("ACTIVE", "SCHEDULED")) { $missedEnd++ }
            $auditIssues.Add("Auction $aid (with bid) status=$($st.status), expected ENDED")
            continue
        }
        $hist = Require-ApiRequest -BaseUrl $BackendUrl -Method "GET" -Path "/api/auctions/$aid/bids?page=0&size=20" -ExpectedStatus 200
        $bids = @($hist.Body.content)
        $wonCount = @($bids | Where-Object { $_.status -eq "WON" }).Count
        if ($bids.Count -ne 1 -or $wonCount -ne 1 -or [decimal]$st.finalPrice -ne 100 -or [string]$st.winnerUserId -ne [string]$accounts.bidder.Id) {
            $duplicateOrCorrupt++
            $auditIssues.Add("Auction $aid corrupt final state: bids=$($bids.Count), won=$wonCount, finalPrice=$($st.finalPrice), winner=$($st.winnerUserId)")
            continue
        }
        $endedCorrect++
    }

    foreach ($aid in $noBidIds) {
        $st = $finalStates[$aid]
        if ($st.status -ne "FAILED") {
            if ($st.status -in @("ACTIVE", "SCHEDULED")) { $missedEnd++ }
            $auditIssues.Add("Auction $aid (no bid) status=$($st.status), expected FAILED")
            continue
        }
        if ($null -ne $st.finalPrice -or $null -ne $st.winnerUserId -or $null -ne $st.winningBidId) {
            $duplicateOrCorrupt++
            $auditIssues.Add("Auction $aid (FAILED) has non-null winner/price fields")
            continue
        }
        $failedCorrect++
    }

    $postBidEnded = Invoke-ApiRequest -BaseUrl $BackendUrl -Method "POST" -Path "/api/auctions/$($withBidIds[0])/bids" -Body @{ amount = 200 } -Token $accounts.seller.Token
    $postBidFailed = Invoke-ApiRequest -BaseUrl $BackendUrl -Method "POST" -Path "/api/auctions/$($noBidIds[0])/bids" -Body @{ amount = 200 } -Token $accounts.bidder.Token
    $postRejected = ($postBidEnded.Status -in @(403, 409) -and $postBidFailed.Status -eq 409)

    $auditPassed = (
        $missedEnd -eq 0 -and
        $endedCorrect -eq $half -and
        $failedCorrect -eq $half -and
        $duplicateOrCorrupt -eq 0 -and
        $postRejected
    )
    $detail = "ended=$endedCorrect/$half, failed=$failedCorrect/$half, missedEnd=$missedEnd, corrupt=$duplicateOrCorrupt, postCloseBids=[$($postBidEnded.Status), $($postBidFailed.Status)]"
    if ($auditIssues.Count -gt 0) {
        $detail += " | sampleIssue=$($auditIssues[0])"
    }
    Write-StepResult -Name "Test2.4_LeaseRecoveryAndFinalAudit" -Passed $auditPassed -Detail $detail
}

try {
    Assert-StackHealthy -Services @("postgres", "backend", "backend-replica", "worker", "frontend")
    Write-StepResult -Name "Precheck_ComposeStackHealthy" -Passed $true -Detail "All 5 services (postgres, backend, backend-replica, worker, frontend) healthy"

    if ($Test -eq "all" -or $Test -eq "failover") {
        Run-Test1Failover
    }
    if ($Test -eq "all" -or $Test -eq "worker") {
        Run-Test2WorkerCrash
    }
} catch {
    Write-StepResult -Name "ChaosRunner_ExecutionError" -Passed $false -Detail $_.Exception.Message
} finally {
    if ($null -ne $activeSseListener) {
        Stop-SseListener -Listener $activeSseListener
        $activeSseListener = $null
    }
    if ($disruptedServices.Count -gt 0) {
        Write-Host "`nRestoring disrupted containers in finally cleanup..." -ForegroundColor Yellow
        foreach ($svc in @($disruptedServices)) {
            try {
                $null = Invoke-Compose -Arguments @("start", $svc)
                $st = Wait-ContainerHealthy -Service $svc -TimeoutSeconds $HealthWaitTimeoutSeconds
                Write-Host "[CLEANUP] Restored $svc ($st)" -ForegroundColor Yellow
            } catch {
                Write-Host "[CLEANUP-WARN] Failed to restore ${svc}: $($_.Exception.Message)" -ForegroundColor Red
            }
        }
    }
}

$totalSteps = $stepResults.Count
$passedSteps = @($stepResults | Where-Object { $_.Passed }).Count
$failedSteps = $totalSteps - $passedSteps

Write-Host "`n=== Chaos Test Summary ===" -ForegroundColor Cyan
Write-Host "Passed: $passedSteps / $totalSteps" -ForegroundColor $(if ($failedSteps -eq 0 -and $totalSteps -gt 0) { "Green" } else { "Red" })

if ($failedSteps -gt 0 -or $totalSteps -eq 0) {
    exit 1
}
exit 0
