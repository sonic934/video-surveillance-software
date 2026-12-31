$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$destDir = Join-Path $root "resources\models"
New-Item -ItemType Directory -Force -Path $destDir | Out-Null
foreach ($name in @("yolov8n.onnx", "yolov8s.onnx")) {
  $dest = Join-Path $destDir $name
  $minBytes = if ($name -eq "yolov8s.onnx") { 20000000 } else { 5000000 }
  if ((Test-Path $dest) -and ((Get-Item $dest).Length -gt $minBytes)) {
    Write-Host "Model already present: $dest"
    continue
  }
  $url = "https://github.com/ultralytics/assets/releases/download/v8.4.0/$name"
  Write-Host "Downloading $url"
  Invoke-WebRequest -Uri $url -OutFile $dest
  if (-not (Test-Path $dest) -or ((Get-Item $dest).Length -lt $minBytes)) {
    throw "$name download failed"
  }
  Write-Host "Saved $dest ($((Get-Item $dest).Length) bytes)"
}
