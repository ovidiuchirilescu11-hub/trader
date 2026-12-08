param([string]$Url = "")
# Creates the TRADER shortcuts inside the TRADER folder (never on the Desktop or in Start):
#   TRADER.lnk          -> the online app in its own Edge window (when -Url is given)
#   TRADER (local).lnk  -> start-local.bat (works without the cloud)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$edge = @("${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe",
          "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe") |
        Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $edge) { throw "Microsoft Edge nu a fost gasit." }
$icon = Join-Path $PSScriptRoot "trader.ico"
$shell = New-Object -ComObject WScript.Shell

if ($Url) {
    $lnk = $shell.CreateShortcut((Join-Path $root "TRADER.lnk"))
    $lnk.TargetPath = $edge
    $lnk.Arguments = "--app=$Url"
    $lnk.WorkingDirectory = Split-Path -Parent $edge
    $lnk.IconLocation = $icon
    $lnk.Description = "TRADER - analiza pietelor"
    $lnk.Save()
}

$local = $shell.CreateShortcut((Join-Path $root "TRADER (local).lnk"))
$local.TargetPath = Join-Path $root "start-local.bat"
$local.WorkingDirectory = $root
$local.IconLocation = $icon
$local.WindowStyle = 7
$local.Description = "TRADER pe laptop, fara cloud"
$local.Save()
Write-Output "Scurtaturile TRADER au fost create in $root"
