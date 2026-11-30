[CmdletBinding()]
param(
  [string]$ProfilePath = "",
  [string]$ZoteroPath = "",
  [string]$PythonPath = "python",
  [string]$XpiPath = "",
  [switch]$Reset,
  [switch]$Launch,
  [ValidateRange(15, 900)][int]$WaitSeconds = 180
)

$ErrorActionPreference = "Stop"
$arguments = @("--wait-seconds", $WaitSeconds)
if ($ProfilePath) { $arguments += @("--profile-path", $ProfilePath) }
if ($ZoteroPath) { $arguments += @("--zotero", $ZoteroPath) }
if ($XpiPath) { $arguments += @("--xpi", $XpiPath) }
if ($Reset) { $arguments += "--reset" }
if ($Launch) { $arguments += "--launch" }

& $PythonPath (Join-Path $PSScriptRoot "zotero_native_e2e.py") @arguments
exit $LASTEXITCODE
