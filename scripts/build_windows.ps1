$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")
python -m pip install --upgrade pip
python -m pip install -r requirements.txt pyinstaller
python -m PyInstaller --noconfirm --clean nvr.spec
if (Test-Path "dist\OnvifNvr-windows.zip") { Remove-Item "dist\OnvifNvr-windows.zip" }
Compress-Archive -Path "dist\OnvifNvr\*" -DestinationPath "dist\OnvifNvr-windows.zip"
Write-Host "Готово: dist\OnvifNvr\OnvifNvr.exe"
Write-Host "Архив: dist\OnvifNvr-windows.zip"
