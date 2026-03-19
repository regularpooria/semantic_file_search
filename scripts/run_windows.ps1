$ErrorActionPreference = "Stop"

$ProjectDir = Split-Path -Parent $PSScriptRoot
$VenvDir = Join-Path $ProjectDir ".venv"
$PythonCmd = if ($env:PYTHON_BIN) { $env:PYTHON_BIN } else { "py" }

if (-not (Get-Command $PythonCmd -ErrorAction SilentlyContinue)) {
    throw "Python launcher not found: $PythonCmd"
}

if ($PythonCmd -eq "py") {
    & py -3 -m venv $VenvDir
} else {
    & $PythonCmd -m venv $VenvDir
}

$VenvPython = Join-Path $VenvDir "Scripts\python.exe"
$VenvPip = Join-Path $VenvDir "Scripts\pip.exe"
$VenvApp = Join-Path $VenvDir "Scripts\semantic-file-search.exe"

& $VenvPython -m pip install --upgrade pip
& $VenvPip install -r (Join-Path $ProjectDir "requirements.txt")
& $VenvApp
