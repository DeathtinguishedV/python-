$ErrorActionPreference = "Stop"
python (Join-Path $PSScriptRoot "build_windows.py")
if ($LASTEXITCODE -ne 0) { throw "Windows build failed." }
