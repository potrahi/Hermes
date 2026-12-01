param(
    [string]$Python = 'python',
    [switch]$SkipCropModel
)

$ErrorActionPreference = 'Stop'
$options = @()
if ($SkipCropModel) { $options += '--skip-crop-model' }
$existing = Join-Path (Split-Path -Parent $PSScriptRoot) '.venv/Scripts/python.exe'
if (Test-Path -LiteralPath $existing -PathType Leaf) { $Python = $existing }
& $Python (Join-Path $PSScriptRoot 'project.py') setup @options
exit $LASTEXITCODE
