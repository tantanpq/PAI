<#
.SYNOPSIS
  Install PAI for the current Windows user. No admin rights needed.

.DESCRIPTION
  Copies PAI into %LOCALAPPDATA%\PAI (or -InstallRoot), writes the `pai`
  command into <root>\bin and adds that folder to YOUR user PATH (not the
  system PATH). The only network use is an optional `pip install tzdata`
  into <root>\app\lib (skip it with -NoPip).
  A nightly task is created ONLY when you pass -NightlyTask; it runs
  hidden, as you, and only refreshes your own PAI files.
  Your data lives in %USERPROFILE%\.pai (or $env:PAI_HOME) and is never
  touched by install or uninstall.

  -Guided is what "Install PAI.cmd" uses: it offers to install Python when
  it is missing, then runs `pai init` and `pai doctor` and asks whether you
  want to connect an AI agent. That connection is off unless you say yes.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File install.ps1
  powershell -ExecutionPolicy Bypass -File install.ps1 -NightlyTask
#>
param(
  [string]$InstallRoot = (Join-Path $env:LOCALAPPDATA "PAI"),
  [string]$Python = "",
  [switch]$NoPath,
  [switch]$NoPip,
  [switch]$NightlyTask,
  [switch]$TaskDryRun,
  [switch]$Guided,
  [string]$NightlyTime = "02:30"
)
$ErrorActionPreference = "Stop"
$src = Split-Path -Parent $MyInvocation.MyCommand.Path

function Find-Python {
  if ($Python) { return $Python }
  foreach ($c in @(@("py", "-3"), @("python"), @("python3"))) {
    try {
      $exe = & $c[0] $c[1..9] -c "import sys; print(sys.executable) if sys.version_info >= (3, 10) else None" 2>$null
      if ($LASTEXITCODE -eq 0 -and $exe) { return ($exe | Select-Object -Last 1).Trim() }
    } catch { }
  }
  throw "Python 3.10 or newer was not found. Install it from python.org (tick 'Add to PATH'), then run this again."
}

try { $py = Find-Python } catch {
  if (-not $Guided -or -not (Get-Command winget -ErrorAction SilentlyContinue)) { throw }
  Write-Host "PAI needs Python, which is not on this computer."
  Write-Host "PAI can cai Python, may nay chua co."
  if ((Read-Host "Install it now, for you only? / Cai ngay? [Y/n]") -match "^[nk]") { throw }
  & winget install --id Python.Python.3.13 --exact --scope user --source winget
  # this window still has the old PATH
  $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [Environment]::GetEnvironmentVariable("Path", "User")
  $py = Find-Python
}
Write-Host "Python: $py"

$app = Join-Path $InstallRoot "app"
$bin = Join-Path $InstallRoot "bin"
New-Item -ItemType Directory -Force -Path $InstallRoot, $bin | Out-Null
if (Test-Path $app) {
  $old = "$app.old-" + (Get-Date -Format "yyyyMMddHHmmss")
  Move-Item $app $old
  Write-Host "Previous version kept at $old"
}
Copy-Item (Join-Path $src "app") $app -Recurse
Copy-Item (Join-Path $src "VERSION"), (Join-Path $src "MANIFEST.json"), (Join-Path $src "uninstall.ps1") $InstallRoot -Force

# check every file against MANIFEST.json (what was built is what runs)
$man = Get-Content (Join-Path $src "MANIFEST.json") -Raw | ConvertFrom-Json
$bad = @()
foreach ($f in $man.files) {
  if (-not $f.path.StartsWith("app/")) { continue }
  $p = Join-Path $InstallRoot ($f.path -replace "/", "\")
  if (-not (Test-Path $p) -or (Get-FileHash $p -Algorithm SHA256).Hash.ToLower() -ne $f.sha256) { $bad += $f.path }
}
if ($bad.Count) { throw "Install check failed for: $($bad -join ', ')" }

if (-not $NoPip) {
  # pip writes notices to stderr; they must not stop the install
  $ErrorActionPreference = "Continue"
  & $py -m pip install --quiet --disable-pip-version-check --no-cache-dir --no-deps --target (Join-Path $app "lib") tzdata 2>&1 | Out-Null
  $pipOk = ($LASTEXITCODE -eq 0)
  $ErrorActionPreference = "Stop"
  if (-not $pipOk) { Write-Host "Note: could not install tzdata (offline?). PAI still reads; 'pai doctor' will remind you." }
}

$cmd = Join-Path $bin "pai.cmd"
# UTF-8 without BOM + code page 65001, so a non-ASCII user name in the
# Python path survives
$lines = "@echo off`r`nchcp 65001 >nul`r`n`"$py`" `"%~dp0..\app\pai.py`" %*`r`n"
[IO.File]::WriteAllText($cmd, $lines, (New-Object Text.UTF8Encoding $false))

if (-not $NoPath) {
  $userPath = [Environment]::GetEnvironmentVariable("Path", "User")
  if (-not (($userPath -split ";") -contains $bin)) {
    $newPath = if ($userPath) { $userPath.TrimEnd(";") + ";" + $bin } else { $bin }
    [Environment]::SetEnvironmentVariable("Path", $newPath, "User")
    Write-Host "Added $bin to your user PATH (open a new terminal to use 'pai')."
  }
}

if ($NightlyTask) {
  $pyw = Join-Path (Split-Path $py) "pythonw.exe"
  if (-not (Test-Path $pyw)) { $pyw = $py }
  $arg = "`"" + (Join-Path $app "pai.py") + "`" nightly"
  if ($TaskDryRun) {
    Write-Host "Nightly task (dry run, not created): PAI-Nightly at $NightlyTime -> $pyw $arg"
  } else {
    $action = New-ScheduledTaskAction -Execute $pyw -Argument $arg
    $trigger = New-ScheduledTaskTrigger -Daily -At $NightlyTime
    $settings = New-ScheduledTaskSettingsSet -Hidden -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Minutes 30)
    Register-ScheduledTask -TaskName "PAI-Nightly" -Action $action -Trigger $trigger -Settings $settings -Description "PAI: validate capsule, refresh PAI Lite files (local only)" -Force | Out-Null
    Write-Host "Nightly task PAI-Nightly created ($NightlyTime, hidden, runs as you)."
  }
}

Write-Host ""
Write-Host "PAI $((Get-Content (Join-Path $src 'VERSION')).Trim()) installed in $InstallRoot"
$paiHome = if ($env:PAI_HOME) { $env:PAI_HOME } else { Join-Path $env:USERPROFILE ".pai" }
$link = Join-Path $paiHome "link\link.json"
if ((Test-Path $link) -and (Get-Content $link -Raw | ConvertFrom-Json).enabled) {
  & $cmd link on     # the connection moves to the new version
}
if (-not $Guided) {
  Write-Host "Next:  pai init      (creates your empty PAI in $paiHome)"
  Write-Host "       pai doctor    (checks everything)"
  Write-Host "       pai link      (optional: let an AI agent work on this computer)"
  return
}
if (-not (Test-Path (Join-Path $paiHome "config.json"))) { & $cmd init }
& $cmd doctor
Write-Host ""
Write-Host "Optional: let an AI agent on another machine work on this computer."
Write-Host "Tuy chon: cho AI agent o may khac lam viec tren may nay."
if ((Read-Host "Set it up now? / Lam ngay? [y/N]") -match "^[yc]") { & $cmd link setup }
Write-Host ""
Write-Host "Done. Open a NEW terminal to use 'pai'. / Xong. Mo terminal MOI de dung 'pai'."
