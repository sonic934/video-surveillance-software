$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")
python -m pip install --upgrade pip
python -m pip install -r requirements.txt pyinstaller

python -m PyInstaller --noconfirm --clean nvr.spec
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed with exit code $LASTEXITCODE" }

$version = (Select-String -Path "src\nvr\__init__.py" -Pattern '__version__ = "([^"]+)"').Matches[0].Groups[1].Value
$iscc = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe"
if (-not (Test-Path $iscc)) { throw "Inno Setup not found: $iscc" }
& $iscc "/DMyAppVersion=$version" "installer\OnvifNvr.iss"
if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed with exit code $LASTEXITCODE" }

$setup = "dist\OnvifNvr-Setup-$version.exe"
if (-not (Test-Path $setup)) { throw "Missing $setup" }
$hash = (Get-FileHash -Algorithm SHA256 -Path $setup).Hash.ToLower()
Set-Content -Path "$setup.sha256" -Value "$hash  OnvifNvr-Setup-$version.exe" -Encoding ascii
Write-Host "Built: $setup"
Write-Host "SHA256: $hash"
