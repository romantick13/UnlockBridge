# Регистрация native host для Firefox (текущий пользователь, админ-права не нужны)
 $ErrorActionPreference = "Stop"
 $root = $PSScriptRoot
 $manifest = Join-Path $root "com.example.mcp_bridge.json"
if (-not (Test-Path $manifest)) { throw "manifest not found: $manifest" }
if (-not (Test-Path (Join-Path $root "run_host.cmd"))) { throw "run_host.cmd not found" }

 $key = "HKCU:\Software\Mozilla\NativeMessagingHosts\com.example.mcp_bridge"
New-Item -Path $key -Force | Out-Null
Set-ItemProperty -Path $key -Name "(default)" -Value $manifest
Write-Host "OK: $key -> $manifest"
