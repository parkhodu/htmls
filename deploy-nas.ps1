[CmdletBinding()]
param(
    [string] $Package = (Join-Path $PSScriptRoot 'dist\nas-docs-workbench.zip')
)

$ErrorActionPreference = 'Stop'
python -B (Join-Path $PSScriptRoot 'deploy_nas.py') $Package
exit $LASTEXITCODE
