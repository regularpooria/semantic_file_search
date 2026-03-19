$ErrorActionPreference = "Stop"

$ProjectDir = Split-Path -Parent $PSScriptRoot
$VenvDir = Join-Path $ProjectDir ".venv"
$PythonCmd = if ($env:PYTHON_BIN) { $env:PYTHON_BIN } else { "py" }

$DesktopDir = [Environment]::GetFolderPath("Desktop")
$ShortcutPath = Join-Path $DesktopDir "Semantic File Search.lnk"
$ScriptPath = $PSCommandPath

# Create or update a desktop shortcut that reruns this setup/launch script.
$WScriptShell = New-Object -ComObject WScript.Shell
$Shortcut = $WScriptShell.CreateShortcut($ShortcutPath)
$Shortcut.TargetPath = "powershell.exe"
$Shortcut.Arguments = "-NoProfile -ExecutionPolicy Bypass -File `"$ScriptPath`""
$Shortcut.WorkingDirectory = $ProjectDir
$Shortcut.Description = "Launch Semantic File Search"
$Shortcut.IconLocation = "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe,0"
$Shortcut.Save()

if (-not (Get-Command $PythonCmd -ErrorAction SilentlyContinue)) {
    throw "Python launcher not found: $PythonCmd"
}

$VenvPython = Join-Path $VenvDir "Scripts\python.exe"
$VenvPip = Join-Path $VenvDir "Scripts\pip.exe"
$VenvApp = Join-Path $VenvDir "Scripts\semantic-file-search.exe"

if (-not (Test-Path $VenvPython)) {
    if ($PythonCmd -eq "py") {
        & py -3 -m venv $VenvDir
    } else {
        & $PythonCmd -m venv $VenvDir
    }
}

& $VenvPython -m pip install --upgrade pip
& $VenvPip install -r (Join-Path $ProjectDir "requirements.txt")
& $VenvApp
