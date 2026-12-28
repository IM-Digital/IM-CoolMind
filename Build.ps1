[CmdletBinding()]
param(
    [string]$Python = "python.exe",
    [string]$Work = (Join-Path $PSScriptRoot "build"),
    [string]$Dist = (Join-Path $PSScriptRoot "dist")
)
$ErrorActionPreference = "Stop"
Push-Location -LiteralPath $PSScriptRoot
try {
    & $Python -B -m unittest discover -s tests
    if ($LASTEXITCODE -ne 0) { throw "Tests failed." }
    $options = @(
        "--noconfirm", "--onefile", "--windowed", "--noupx", "--optimize", "2",
        "--log-level", "WARN", "--name", "IM-CoolMind", "--icon", "$PSScriptRoot\IM-CoolMind.ico",
        "--workpath", $Work, "--specpath", $Work, "--distpath", $Dist,
        "--version-file", "$PSScriptRoot\version_info.txt",
        "--add-data", "$PSScriptRoot\config.json:.",
        "--add-data", "$PSScriptRoot\coolmind\dashboard.html:coolmind",
        "--add-data", "$PSScriptRoot\coolmind\icon.svg:coolmind",
        "--add-data", "$PSScriptRoot\coolmind\vendor:coolmind/vendor",
        "$PSScriptRoot\main.py"
    )
    & $Python -B -m PyInstaller @options
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed." }
    Get-FileHash -LiteralPath (Join-Path $Dist "IM-CoolMind.exe")
} finally {
    Pop-Location
}
