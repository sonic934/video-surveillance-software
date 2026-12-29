$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")
python -m pip install --upgrade pip
python -m pip install -r requirements.txt pyinstaller

python -m PyInstaller --noconfirm --clean nvr.spec
if ($LASTEXITCODE -ne 0) { throw "PyInstaller завершился с кодом $LASTEXITCODE" }

$exe = "dist\OnvifNvr.exe"
if (-not (Test-Path $exe)) { throw "Не найден $exe" }
Write-Host "Готово: $exe"
Write-Host "Размер: $((Get-Item $exe).Length) байт"
