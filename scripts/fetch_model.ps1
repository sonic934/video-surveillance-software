$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$destDir = Join-Path $root "resources\models"
$dest = Join-Path $destDir "yolov8n.onnx"
New-Item -ItemType Directory -Force -Path $destDir | Out-Null
if ((Test-Path $dest) -and ((Get-Item $dest).Length -gt 1000000)) {
  Write-Host "Model already present: $dest"
  exit 0
}
$url = "https://github.com/ultralytics/assets/releases/download/v8.4.0/yolov8n.onnx"
Write-Host "Downloading $url"
Invoke-WebRequest -Uri $url -OutFile $dest
if (-not (Test-Path $dest) -or ((Get-Item $dest).Length -lt 1000000)) {
  throw "yolov8n.onnx download failed"
}
Write-Host "Saved $dest ($((Get-Item $dest).Length) bytes)"
