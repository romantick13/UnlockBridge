#Requires -Version 5.1
[CmdletBinding()]
param(
    [string]$ExtensionId,
    [string]$HostName = "com.example.mcp_bridge",
    [switch]$Force
)

$ErrorActionPreference = "Stop"

$root = $PSScriptRoot
$repoRoot = Split-Path -Parent $root

$extManifestPath = Join-Path $root "ext\manifest.json"
$launcherPath = Join-Path $root "run_host.cmd"
$nativeManifestPath = Join-Path $root "$HostName.json"

$pythonPath = Join-Path $repoRoot ".venv\Scripts\python.exe"
$hostMainPath = Join-Path $root "host_main.py"

Write-Host "UnlockBridge native host installer"
Write-Host "root:             $root"
Write-Host "repoRoot:         $repoRoot"
Write-Host "python venv:      $pythonPath"
Write-Host "host_main:        $hostMainPath"
Write-Host "launcher:         $launcherPath"
Write-Host "native manifest:  $nativeManifestPath"
Write-Host ""

if (-not (Test-Path -LiteralPath $hostMainPath)) {
    throw "host_main.py not found: $hostMainPath"
}

if (-not (Test-Path -LiteralPath $extManifestPath)) {
    throw "ext/manifest.json not found: $extManifestPath"
}

if (-not (Test-Path -LiteralPath $pythonPath)) {
    throw @"
Python venv not found:
  $pythonPath

Create it from repo root:
  cd "$repoRoot"
  python -m venv .venv
  .venv\Scripts\pip install -r requirements.txt -r requirements-bridge.txt
"@
}

# Переносимый launcher. Если его нет — создаём. Если есть и указан -Force — перезаписываем.
$launcherContent = @'
@echo off
setlocal

set "BASE=%~dp0.."
set "PY=%BASE%\.venv\Scripts\python.exe"
set "MAIN=%BASE%\mcpbridge\host_main.py"

if not exist "%PY%" (
  echo UnlockBridge Python venv not found: "%PY%" 1>&2
  echo Create it from repo root: 1>&2
  echo   python -m venv .venv 1>&2
  echo   .venv\Scripts\pip install -r requirements.txt -r requirements-bridge.txt 1>&2
  exit /b 1
)

if not exist "%MAIN%" (
  echo UnlockBridge host not found: "%MAIN%" 1>&2
  exit /b 1
)

"%PY%" "%MAIN%" %*

endlocal
'@

if ($Force -or -not (Test-Path -LiteralPath $launcherPath)) {
    Set-Content -LiteralPath $launcherPath -Value $launcherContent -Encoding ASCII
    Write-Host "Generated launcher: $launcherPath"
} else {
    Write-Host "Launcher already exists: $launcherPath"
    Write-Host "Use -Force to overwrite."
}

# Firefox требует абсолютный путь в native messaging manifest.
# Он вычисляется локально и не хардкодится в репозитории.
$launcherAbs = (Resolve-Path -LiteralPath $launcherPath).Path

# Читаем ID расширения из ext/manifest.json, если не передан явно.
$geckoId = $null

try {
    $extManifest = Get-Content -LiteralPath $extManifestPath -Raw -Encoding UTF8 | ConvertFrom-Json

    if (
        $extManifest.browser_specific_settings -and
        $extManifest.browser_specific_settings.gecko -and
        $extManifest.browser_specific_settings.gecko.id
    ) {
        $geckoId = $extManifest.browser_specific_settings.gecko.id
    }
} catch {
    Write-Warning "Failed to parse ext/manifest.json: $($_.Exception.Message)"
}

if (-not $ExtensionId) {
    $ExtensionId = $geckoId
}

if (-not $ExtensionId) {
    throw @"
Extension ID not found.

Add to ext/manifest.json:
  "browser_specific_settings": {
    "gecko": {
      "id": "unlockbridge@example.local"
    }
  }

Or run:
  .\install_host.ps1 -ExtensionId "ID_FROM_ABOUT_DEBUGGING"
"@
}

Write-Host "Allowed extension: $ExtensionId"

$manifestObject = [ordered]@{
    name               = $HostName
    description        = "UnlockBridge native messaging host"
    path               = $launcherAbs
    type               = "stdio"
    allowed_extensions = @($ExtensionId)
}

$manifestJson = $manifestObject | ConvertTo-Json -Depth 5

# UTF-8 без BOM, чтобы Firefox не спотыкался.
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText($nativeManifestPath, $manifestJson, $utf8NoBom)

Write-Host "Generated native manifest: $nativeManifestPath"

$regPath = "HKCU:\Software\Mozilla\NativeMessagingHosts\$HostName"

New-Item -Path $regPath -Force | Out-Null
Set-ItemProperty -Path $regPath -Name "(default)" -Value $nativeManifestPath

Write-Host ""
Write-Host "Registered native host:"
Write-Host "  $regPath"
Write-Host "  default = $nativeManifestPath"
Write-Host ""
Write-Host "Next steps:"
Write-Host "  1. Fully close Firefox."
Write-Host "  2. Open Firefox again."
Write-Host "  3. Load/reload temporary add-on from ext/manifest.json."
Write-Host "  4. Reload chat tab."
Write-Host "  5. Popup should show: connected"

$configExample = Join-Path $root "bridge_config.example.json"
$configPath    = Join-Path $root "bridge_config.json"

if (-not (Test-Path -LiteralPath $configExample)) {
    throw "bridge_config.example.json not found: $configExample"
}

if (-not (Test-Path -LiteralPath $configPath)) {
    Copy-Item -LiteralPath $configExample -Destination $configPath
    Write-Host ""
    Write-Host "Created local config:"
    Write-Host "  $configPath"
    Write-Host ""
    Write-Host "IMPORTANT: edit workspaces.project and db_path before first use."
} else {
    Write-Host ""
    Write-Host "Local config already exists:"
    Write-Host "  $configPath"
}
