param(
    [string]$Image = "tradelab:v1.0.0-rc3",
    [string]$ContainerName = "tradelab-web",
    [string]$OllamaUrl = $(if ($env:OLLAMA_BASE_URL) { $env:OLLAMA_BASE_URL } else { "http://172.18.160.1:11435" }),
    [string]$Model = $(if ($env:TRADELAB_MODEL) { $env:TRADELAB_MODEL } else { "qwen3:8b" }),
    [string]$DbPath = "/app/data/tradelab.db",
    [int]$Port = 8000
)

$ErrorActionPreference = "Stop"

function Invoke-NativeCommand {
    param(
        [scriptblock]$Command
    )
    $prev = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $output = & $Command 2>&1
        $exitCode = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $prev
    }
    return [PSCustomObject]@{
        ExitCode = $exitCode
        Output   = ($output | ForEach-Object { $_.ToString() }) -join "`n"
    }
}

Write-Host "正在檢查 Podman Machine 狀態..."
$machineCheck = Invoke-NativeCommand { podman machine list --format "{{.Name}}|{{.Running}}" }
if ($machineCheck.ExitCode -ne 0) {
    Write-Error "無法取得 Podman Machine 狀態：`n$($machineCheck.Output)"
    exit 1
}

$isRunning = ($machineCheck.Output -split "`r?`n") | Where-Object { $_ -match "\|true$" }
if ($isRunning) {
    Write-Host "Podman Machine 已運行，直接繼續。"
} else {
    Write-Host "Podman Machine 尚未運行，正在啟動..."
    $startRes = Invoke-NativeCommand { podman machine start }
    if ($startRes.ExitCode -ne 0 -and $startRes.Output -notmatch "already running") {
        Write-Error "Podman Machine 啟動失敗：`n$($startRes.Output)"
        exit 1
    }
    Write-Host "Podman Machine 啟動完成。"
}

# 檢查容器名稱衝突（不擅自停止現有容器）
$existingContainer = Invoke-NativeCommand {
    podman ps -a --filter "name=^/${ContainerName}$" --format "{{.Names}}|{{.Status}}"
}
if ($existingContainer.ExitCode -ne 0) {
    Write-Error "無法檢查現有容器狀態：`n$($existingContainer.Output)"
    exit 1
}
if ($existingContainer.Output.Trim()) {
    Write-Error "容器名稱 '$ContainerName' 已被使用（$($existingContainer.Output.Trim())）。請先手動確認或改用 -ContainerName 指定其他名稱。"
    exit 1
}

# 檢查本機 Port 是否已被佔用（不擅自停止其他服務）
$portInUse = $false
$tcpClient = New-Object System.Net.Sockets.TcpClient
try {
    $async = $tcpClient.BeginConnect("127.0.0.1", $Port, $null, $null)
    if ($async.AsyncWaitHandle.WaitOne(300)) {
        $tcpClient.EndConnect($async)
        $portInUse = $true
    }
} catch {
    $portInUse = $false
} finally {
    $tcpClient.Close()
}
if ($portInUse) {
    Write-Error "本機 Port $Port 已被其他服務佔用，請先手動釋放或使用 -Port 指定其他連接埠。"
    exit 1
}

# 檢查 Ollama 連線
Write-Host "正在檢查 Ollama 連線 ($OllamaUrl)..."
try {
    $tags = Invoke-RestMethod -Uri "$($OllamaUrl.TrimEnd('/'))/api/tags" -TimeoutSec 3
    $hasModel = $false
    if ($tags.models) {
        $hasModel = @($tags.models | Where-Object { $_.name -eq $Model -or ($_.name -split ":")[0] -eq $Model }).Count -gt 0
    }
    if ($hasModel) {
        Write-Host "Ollama 連線正常，模型 $Model 可用。"
    } else {
        Write-Warning "Ollama 已連線，但找不到模型 $Model（可執行 ollama pull $Model）。Web UI 仍可啟動。"
    }
} catch {
    Write-Warning "目前無法連線至 Ollama ($OllamaUrl)：$($_.Exception.Message)。Web UI 仍會啟動，但對話功能將顯示離線。"
}

$DataDir = Join-Path (Get-Location) "data"
if (-not (Test-Path $DataDir)) {
    New-Item -ItemType Directory -Path $DataDir | Out-Null
}

Write-Host "啟動 TradeLab Web UI: http://127.0.0.1:$Port"
Write-Host "映像檔: $Image | 容器名稱: $ContainerName | 資料庫: $DbPath"

$prevEA = $ErrorActionPreference
$ErrorActionPreference = "Continue"
try {
    $envArgs = @(
        "-e", "OLLAMA_BASE_URL=$OllamaUrl",
        "-e", "OLLAMA_URL=$OllamaUrl",
        "-e", "TRADELAB_MODEL=$Model",
        "-e", "TRADELAB_DB_PATH=$DbPath"
    )
    if ($env:TELEGRAM_BOT_TOKEN) { $envArgs += @("-e", "TELEGRAM_BOT_TOKEN=$($env:TELEGRAM_BOT_TOKEN)") }
    if ($env:TELEGRAM_CHAT_ID) { $envArgs += @("-e", "TELEGRAM_CHAT_ID=$($env:TELEGRAM_CHAT_ID)") }
    if ($env:TRADELAB_AUTO_START_MONITOR) { $envArgs += @("-e", "TRADELAB_AUTO_START_MONITOR=$($env:TRADELAB_AUTO_START_MONITOR)") }

    podman run --rm `
        --name $ContainerName `
        -p "127.0.0.1:${Port}:8000" `
        @envArgs `
        -v "${DataDir}:/app/data:rw" `
        $Image
    $runExit = $LASTEXITCODE
} finally {
    $ErrorActionPreference = $prevEA
}

if ($runExit -ne 0) {
    exit $runExit
}
