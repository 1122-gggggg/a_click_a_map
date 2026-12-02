param([switch]$Diagnose)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$project = Split-Path -Parent $PSScriptRoot
$distro = $env:ACAM_WSL_DISTRO
$repo = $env:ACAM_WSL_REPO
$logDir = Join-Path $env:LOCALAPPDATA 'a_click_a_map'
$log = Join-Path $logDir $(if ($Diagnose) { 'diagnostics.log' } else { 'launcher.log' })
$code = 1
try {
    New-Item -ItemType Directory -Force -Path $logDir | Out-Null
    Start-Transcript -LiteralPath $log -Force | Out-Null
    Write-Host "無人機地圖工作台 · Windows $([Environment]::OSVersion.Version)"
    if (-not (Get-Command wsl.exe -ErrorAction SilentlyContinue)) {
        throw '找不到 WSL。請安裝 WSL2、Ubuntu 與 WSLg，再重新啟動。'
    }
    # A launcher opened in Explorer under \\wsl.localhost belongs to that distribution.
    if ($project -match '^\\\\(?:wsl\$|wsl\.localhost)\\([^\\]+)\\(.+)$') {
        if (-not $distro) { $distro = $Matches[1] }
        if (-not $repo) { $repo = '/' + $Matches[2].Replace('\', '/') }
    }
    $options = @()
    if ($distro) { $options = @('--distribution', $distro) }
    $kernel = & wsl.exe @options --cd '~' --exec uname -r
    if ($LASTEXITCODE -ne 0) {
        throw '無法進入 Linux。請用 wsl -l -v 確認已安裝 Ubuntu 且版本為 2；多發行版可設定 ACAM_WSL_DISTRO。'
    }
    Write-Host "Linux 核心 $kernel"
    if (-not $repo) {
        foreach ($candidate in @('a_click_a_map', 'acam')) {
            & wsl.exe @options --cd '~' --exec test -f "$candidate/gui.sh"
            if ($LASTEXITCODE -eq 0) {
                $repo = (& wsl.exe @options --cd '~' --exec realpath $candidate).Trim()
                break
            }
        }
    }
    if (-not $repo) {
        throw '找不到已安裝的工作台。請從 Ubuntu 專案資料夾開啟本啟動器，或將 ACAM_WSL_REPO 設為專案的 Linux 絕對路徑。'
    }
    Write-Host "工作台位置 $repo"
    & wsl.exe @options --cd $repo --exec test -f gui.sh
    if ($LASTEXITCODE -ne 0) { throw "無法讀取 $repo/gui.sh，請確認 ACAM_WSL_REPO 及發行版。" }
    $launch = @('bash', './gui.sh')
    if ($Diagnose) { $launch += '--diagnose' }
    & wsl.exe @options --cd $repo --exec @launch
    $code = $LASTEXITCODE
    if ($code -ne 0 -and -not $Diagnose) {
        Write-Host '啟動失敗。請雙擊「系統診斷.cmd」，將結果交給安裝人員。'
    }
} catch {
    Write-Host $_.Exception.Message
} finally {
    Write-Host "Windows 紀錄：$log"
    try { Stop-Transcript | Out-Null } catch {}
}
exit $code
