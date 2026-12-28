<#
.SYNOPSIS
  Installs the newest PAI with one line, typed into PowerShell:

    irm https://raw.githubusercontent.com/tantanpq/PAI/main/get.ps1 | iex

.DESCRIPTION
  The same zip and the same installer as by hand. It is fetched from PAI's
  Releases page, compared with the SHA-256 GitHub lists for it, unpacked in a
  temporary folder and installed for this Windows user. No admin rights, and
  no Windows setting is changed. One step less than by hand: nothing has to be
  unblocked, because no file comes through the browser.
  $env:PAI_TAG = "beta-v0.20.1" before it takes that release instead.
#>
& {
  $ErrorActionPreference = "Stop"
  $ProgressPreference = "SilentlyContinue"    # its bar makes the download slow
  [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
  $page = "https://github.com/tantanpq/PAI/releases"
  $dir = Join-Path ([IO.Path]::GetTempPath()) ("pai-get-" + [guid]::NewGuid())
  try {
    $all = Invoke-RestMethod "https://api.github.com/repos/tantanpq/PAI/releases?per_page=30" -UseBasicParsing
    $file = $null
    foreach ($r in $all) {
      if ($r.draft -or ($env:PAI_TAG -and $r.tag_name -ne $env:PAI_TAG)) { continue }
      $file = $r.assets | Where-Object { $_.name -match '^PAI-\d+\.\d+\.\d+\.zip$' } | Select-Object -First 1
      if ($file) { break }
    }
    if (-not $file -or $file.digest -notmatch '^sha256:([0-9a-f]{64})$') { throw "no PAI to install was found" }
    $want = $Matches[1]
    Write-Host "Getting $($file.name) ($([math]::Ceiling($file.size / 1MB)) MB) ..."
    New-Item -ItemType Directory $dir | Out-Null
    $zip = Join-Path $dir "PAI.zip"
    Invoke-WebRequest $file.browser_download_url -OutFile $zip -UseBasicParsing
    # not Get-FileHash: see install.ps1
    $sha = [Security.Cryptography.SHA256]::Create()
    $s = [IO.File]::OpenRead($zip)
    try { $got = [BitConverter]::ToString($sha.ComputeHash($s)).Replace("-", "").ToLower() } finally { $s.Dispose() }
    if ($got -ne $want) { throw "the download is not the file on the Releases page" }
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [IO.Compression.ZipFile]::ExtractToDirectory($zip, $dir)
  } catch {
    Write-Host "PAI was not installed: $($_.Exception.Message)" -ForegroundColor Red
    Write-Host "Nothing was changed. Try again, or install by hand from $page"
    if (Test-Path $dir) { Remove-Item $dir -Recurse -Force -ErrorAction SilentlyContinue }
    return
  }
  try {
    # in a PowerShell of its own: this window's rules for scripts stay
    & "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File (Join-Path $dir "PAI\install.ps1") -Guided
  } finally {
    Remove-Item $dir -Recurse -Force -ErrorAction SilentlyContinue
  }
}
