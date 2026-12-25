<#
.SYNOPSIS
  The one administrator step of `pai link` with --via ssh.

.DESCRIPTION
  -Add: if this computer has no OpenSSH server, installs the one that
  comes with Windows, allows keys only (no passwords) and lets in only
  the local network and Tailscale. A server that is already there keeps
  its settings. Then adds one key line for the agent; that key can start
  the PAI relay and nothing else.
  -Remove: takes that line out. Nothing else is changed.
#>
param(
  [string]$Add = "",
  [string]$Remove = "",
  [Parameter(Mandatory = $true)][string]$Keys,
  [string]$Line64 = "",
  [Parameter(Mandatory = $true)][string]$Out
)
$ErrorActionPreference = "Stop"
$utf8 = New-Object Text.UTF8Encoding $false
try {
  $name = "$Add$Remove"
  if ($name -notmatch "^[a-z0-9][a-z0-9_-]{0,31}$") { throw "bad agent name" }

  if ($Add) {
    if (-not (Get-Service sshd -ErrorAction SilentlyContinue)) {
      Add-WindowsCapability -Online -Name "OpenSSH.Server~~~~0.0.1.0" | Out-Null
      # the first start writes the default sshd_config
      Start-Service sshd
      Stop-Service sshd
      $cfg = Join-Path $env:ProgramData "ssh\sshd_config"
      $text = [IO.File]::ReadAllText($cfg)
      # sshd uses the first value it reads
      [IO.File]::WriteAllText($cfg, "PasswordAuthentication no`r`nKbdInteractiveAuthentication no`r`n" + $text, $utf8)
      Get-NetFirewallRule -Name "OpenSSH-Server-In-TCP" -ErrorAction SilentlyContinue |
        Set-NetFirewallRule -RemoteAddress @("LocalSubnet", "100.64.0.0/10") -Profile Any
      Set-Service sshd -StartupType Automatic
    }
    if ((Get-Service sshd).Status -ne "Running") { Start-Service sshd }
  }

  $lines = @()
  if (Test-Path -LiteralPath $Keys) {
    $lines = @([IO.File]::ReadAllLines($Keys) | Where-Object { -not $_.TrimEnd().EndsWith(" pai-link:$name") })
  } else {
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $Keys) | Out-Null
  }
  if ($Add) { $lines += [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($Line64)) }
  $isNew = -not (Test-Path -LiteralPath $Keys)
  [IO.File]::WriteAllText($Keys, (($lines | ForEach-Object { "$_`n" }) -join ""), $utf8)
  if ($isNew -and $Keys.StartsWith($env:ProgramData, [StringComparison]::OrdinalIgnoreCase)) {
    # sshd ignores this file unless only SYSTEM and Administrators have it
    & icacls.exe $Keys /inheritance:r /grant "*S-1-5-32-544:F" /grant "*S-1-5-18:F" | Out-Null
  }
  [IO.File]::WriteAllText($Out, "ok", $utf8)
} catch {
  [IO.File]::WriteAllText($Out, "ssh setup failed: $($_.Exception.Message)", $utf8)
  exit 1
}
