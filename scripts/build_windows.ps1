$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")
python -m pip install --upgrade pip
python -m pip install -r requirements.txt pyinstaller
python -m PyInstaller --noconfirm --clean nvr.spec

$seven = @(
    "${env:ProgramFiles}\7-Zip\7z.exe",
    "${env:ProgramFiles(x86)}\7-Zip\7z.exe"
) | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $seven) {
    $cmd = Get-Command 7z -ErrorAction SilentlyContinue
    if ($cmd) { $seven = $cmd.Source }
}
if (-not $seven) {
    throw "7-Zip не найден. Установите 7-Zip и повторите сборку."
}

$archive = "dist\OnvifNvr-windows.7z"
if (Test-Path $archive) { Remove-Item $archive -Force }
& $seven a -t7z -mx=9 -m0=lzma2 -md=64m -mfb=64 -ms=on $archive "dist\OnvifNvr"
if ($LASTEXITCODE -ne 0) { throw "7-Zip завершился с кодом $LASTEXITCODE" }

Write-Host "Готово: dist\OnvifNvr\OnvifNvr.exe"
Write-Host "Архив: $archive"
