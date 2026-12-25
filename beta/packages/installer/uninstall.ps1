<#
.SYNOPSIS
  Remove the PAI program for the current user. Your data is kept.

.DESCRIPTION
  Switches `pai link` off and removes what it set up, then removes the
  PAI-Nightly task (if any), the <root>\bin entry from your
  user PATH, and the program folder <root> (default %LOCALAPPDATA%\PAI).
  Your data in %USERPROFILE%\.pai (or $env:PAI_HOME) is NOT touched;
  delete that folder yourself if you want it gone.
#>
param(
  [string]$InstallRoot = (Join-Path $env:LOCALAPPDATA "PAI"),
  [switch]$KeepPath
)
$ErrorActionPreference = "Stop"
$bin = Join-Path $InstallRoot "bin"

if (Get-ScheduledTask -TaskName "PAI-Nightly" -ErrorAction SilentlyContinue) {
  Unregister-ScheduledTask -TaskName "PAI-Nightly" -Confirm:$false
  Write-Host "Removed task PAI-Nightly."
}
$pai = Join-Path $bin "pai.cmd"
if ((Test-Path $pai) -and (Test-Path (Join-Path $InstallRoot "app\packages\link"))) {
  # stop remote agents and take away autostart, Tailscale port and ssh keys
  & $pai link clean
}
if (-not $KeepPath) {
  $userPath = [Environment]::GetEnvironmentVariable("Path", "User")
  $parts = ($userPath -split ";") | Where-Object { $_ -and $_ -ne $bin }
  [Environment]::SetEnvironmentVariable("Path", ($parts -join ";"), "User")
}
if (Test-Path (Join-Path $InstallRoot "app\pai.py")) {
  Set-Location $env:TEMP
  Remove-Item $InstallRoot -Recurse -Force
  Write-Host "Removed $InstallRoot"
} else {
  Write-Host "No PAI install found at $InstallRoot (nothing removed)."
}
$home_ = if ($env:PAI_HOME) { $env:PAI_HOME } else { Join-Path $env:USERPROFILE ".pai" }
Write-Host "Your data is still in $home_ (not removed)."
