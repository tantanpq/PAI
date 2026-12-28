# Tries the published beta on a throwaway machine. See windows-trial.yml.
param([ValidateSet("plain", "strict")][string]$How)
$ErrorActionPreference = "Continue"
$tag = "beta-v0.20.1"; $name = "PAI-0.20.1.zip"
$sha = "0d1c07c6689b53dd39b2e17f617ce5d1022a2c7ad918ec50713e48e2233a3265"
$work = Join-Path $env:RUNNER_TEMP "trial-$How"
New-Item -ItemType Directory -Force $work | Out-Null
$ps51 = "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"
function Say($t) { Write-Host "`n=== $t" }
function Run($what, [scriptblock]$b) {
  Say $what
  $out = & $b 2>&1 | Out-String -Width 220
  Write-Host ($out.Trim() -split "`r?`n" | Select-Object -Last 25 | Out-String)
  Write-Host "exit $LASTEXITCODE"
}
Say "machine"
(Get-CimInstance Win32_OperatingSystem | Select-Object Caption, BuildNumber, OSArchitecture | Format-List | Out-String).Trim()
$since = Get-Date
if ($How -eq "strict") {
  Say "rules"
  $src = "$env:SystemRoot\schemas\CodeIntegrity\ExamplePolicies\SmartAppControl.xml"
  if (-not (Test-Path $src)) { Write-Host "no SmartAppControl.xml here"; Get-ChildItem (Split-Path $src) | Select-Object -Expand Name; exit 1 }
  $xml = Join-Path $work "sac.xml"; Copy-Item $src $xml
  [xml]$p = Get-Content $xml
  $rules = $p.SiPolicy.Rules.Rule | ForEach-Object { $_.Option }
  Write-Host ($rules -join "; ")
  # Microsoft's page: this option has to go before the example can be used
  foreach ($r in @($p.SiPolicy.Rules.Rule)) { if ($r.Option -eq "Enabled:Conditional Windows Lockdown Policy") { [void]$p.SiPolicy.Rules.RemoveChild($r) } }
  $p.Save($xml)
  # its own number belongs to Windows
  & $ps51 -NoProfile -Command "Set-CIPolicyIdInfo -FilePath '$xml' -ResetPolicyID"
  [xml]$p = Get-Content $xml
  $cip = Join-Path $work "$($p.SiPolicy.PolicyID).cip"
  & $ps51 -NoProfile -Command "ConvertFrom-CIPolicy -XmlFilePath '$xml' -BinaryFilePath '$cip'"
  & CiTool.exe --update-policy $cip -json
  Start-Sleep 8
  (& CiTool.exe --list-policies -json | ConvertFrom-Json).Policies | Where-Object IsEnforced | ForEach-Object { Write-Host "in force: $($_.FriendlyName) $($_.PolicyID)" }
}
Run "Windows PowerShell's language" { & $ps51 -NoProfile -Command '$ExecutionContext.SessionState.LanguageMode' }
$zip = Join-Path $work $name
Run "download" { curl.exe -sSL -o $zip "https://github.com/tantanpq/PAI/releases/download/$tag/$name" }
if ((Get-FileHash $zip).Hash -ne $sha) { Write-Host "wrong file"; exit 1 }
# as a browser saves it, and as Explorer unpacks it: every file keeps the mark
Set-Content -Path $zip -Stream Zone.Identifier -Value "[ZoneTransfer]`r`nZoneId=3"
$un = Join-Path $work "marked"
Expand-Archive $zip $un
Get-ChildItem $un -Recurse -File | ForEach-Object { Set-Content -LiteralPath $_.FullName -Stream Zone.Identifier -Value "[ZoneTransfer]`r`nZoneId=3" }
$pai = Join-Path $un "PAI"
$env:USERPROFILE = Join-Path $work "Lan Anh & co"; $env:LOCALAPPDATA = Join-Path $env:USERPROFILE "AppData\Local"
New-Item -ItemType Directory -Force $env:LOCALAPPDATA | Out-Null
Run "double-click, files marked as from the internet" { cmd /c "`"$pai\Install PAI.cmd`" < nul" }
Say "unblock"
Get-ChildItem $un -Recurse -File | Unblock-File
Run "install" { & $ps51 -NoProfile -ExecutionPolicy Bypass -File "$pai\install.ps1" -NoPath -WithTom }
$cmd = Join-Path $env:LOCALAPPDATA "PAI\bin\pai.cmd"
Run "doctor" { cmd /c "`"$cmd`" doctor" }
Run "note" { cmd /c "`"$cmd`" init"; cmd /c "`"$cmd`" add Trip `"Da Lat in March`""; cmd /c "`"$cmd`" --text recall Trip --include-unapproved" }
$launch = Join-Path $env:LOCALAPPDATA "Programs\TOM-PAI\LAUNCH.ps1"
# TOM does not run as administrator, which this machine's user is
$log = Join-Path $work "tom.log"; $bat = Join-Path $work "tom.cmd"
Set-Content $bat "@echo off`r`n`"$ps51`" -NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$launch`" > `"$log`" 2>&1`r`necho ended %errorlevel% >> `"$log`""
Run "TOM starts" { runas /trustlevel:0x20000 $bat; foreach ($i in 1..45) { Start-Sleep 2; if ((Test-Path $log) -and (Select-String "^ended" $log -Quiet)) { break } }; Get-Content $log }
Run "TOM answers" { curl.exe -sS -m 10 http://127.0.0.1:4891/api/ready }
Say "what Windows stopped"
foreach ($log in "Microsoft-Windows-CodeIntegrity/Operational", "Microsoft-Windows-AppLocker/MSI and Script") {
  Get-WinEvent -FilterHashtable @{LogName = $log; StartTime = $since } -ErrorAction SilentlyContinue |
    Where-Object Id -in 3033, 3076, 3077, 8028, 8029, 8036, 8040 |
    Group-Object { "$($_.Id) " + (($_.Message -split "`r?`n")[0]) } | Select-Object -First 25 | ForEach-Object { Write-Host "$($_.Count)x $($_.Name)" }
}
exit 0
