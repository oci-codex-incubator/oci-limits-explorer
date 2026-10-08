param([int]$Port = 8765, [switch]$NoBrowser)
$ErrorActionPreference = 'Stop'
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) { throw 'Install uv before launching.' }
Remove-Item Env:OCI_LIMITS_RESOURCE_PRINCIPAL -ErrorAction SilentlyContinue
Set-Location (Split-Path $PSScriptRoot -Parent)
$launchArgs = @('run', 'oci-limits', '--port', "$Port")
if ($NoBrowser) { $launchArgs += '--no-browser' }
& uv @launchArgs
exit $LASTEXITCODE
