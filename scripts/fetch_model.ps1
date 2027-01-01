$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$destDir = Join-Path $root "resources\models"
New-Item -ItemType Directory -Force -Path $destDir | Out-Null
$expected = @{
  "yolov8n.onnx" = "b2bc52f40e8e1c532427d5bde3575a5d5b571b739fab2c6df443733ed1589cbd"
  "yolov8s.onnx" = "111b9b7df6f1256ec4fa9c9258f10bd824a48da75f7bc575d2f2634c2171ebf7"
}
foreach ($name in @("yolov8n.onnx", "yolov8s.onnx")) {
  $dest = Join-Path $destDir $name
  $minBytes = if ($name -eq "yolov8s.onnx") { 20000000 } else { 5000000 }
  $want = $expected[$name]
  if ((Test-Path $dest) -and ((Get-Item $dest).Length -gt $minBytes)) {
    $have = (Get-FileHash -Algorithm SHA256 -Path $dest).Hash.ToLower()
    if ($have -eq $want) {
      Write-Host "Model already present: $dest"
      continue
    }
    Write-Host "Model hash mismatch, downloading again: $dest"
  }
  $url = "https://github.com/ultralytics/assets/releases/download/v8.4.0/$name"
  Write-Host "Downloading $url"
  Invoke-WebRequest -Uri $url -OutFile $dest
  if (-not (Test-Path $dest) -or ((Get-Item $dest).Length -lt $minBytes)) {
    throw "$name download failed"
  }
  $have = (Get-FileHash -Algorithm SHA256 -Path $dest).Hash.ToLower()
  if ($have -ne $want) {
    throw "$name SHA-256 mismatch"
  }
  Write-Host "Saved $dest ($((Get-Item $dest).Length) bytes)"
}
