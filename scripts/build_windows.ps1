$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")
python -m pip install --upgrade pip
python -m pip install -r requirements.txt pyinstaller

$upx = Get-Command upx -ErrorAction SilentlyContinue
if (-not $upx) {
    Write-Host "UPX не найден в PATH. PyInstaller соберёт EXE без UPX, если upx.exe недоступен."
}

python -m PyInstaller --noconfirm --clean nvr.spec
if ($LASTEXITCODE -ne 0) { throw "PyInstaller завершился с кодом $LASTEXITCODE" }

$exe = "dist\OnvifNvr.exe"
if (-not (Test-Path $exe)) { throw "Не найден $exe" }
Write-Host "Готово: $exe"
Write-Host "Размер: $((Get-Item $exe).Length) байт"
