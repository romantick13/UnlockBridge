@echo off
powershell -NoProfile -Command "Get-NetTCPConnection -State Listen -LocalPort 8790 -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.OwningProcess -Force; Write-Host ('killed pid ' + $_.OwningProcess) }"
