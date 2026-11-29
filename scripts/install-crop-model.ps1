$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root '.venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    python -m venv (Join-Path $root '.venv')
    if ($LASTEXITCODE -ne 0) { throw 'Could not create the Hermes Python environment.' }
}

& $python -m pip --isolated install --index-url https://pypi.org/simple -r (Join-Path $root 'requirements-crop.txt')
if ($LASTEXITCODE -ne 0) { throw 'Could not install the crop model runtime.' }

$directory = Join-Path $root 'models/PP-DocLayout-S'
New-Item -ItemType Directory -Force $directory | Out-Null
$revision = '8ac289e66575bb9bba6e15c53719d8b15cc9b3b2'
$hashes = @{
    'inference.json' = 'AC09E931895D4C442E5379AB3B7E9B583BAF288E816AB7675CA519DA9EB2A9D7'
    'inference.pdiparams' = '491C3382D84CA04D2033AFBEE0C105942ED82FEA392BB4A19170646ADEBE088A'
    'inference.yml' = '6F690098C438214C67822239A568F0BC2BBE97A8F02FBA93E492D4F2C47523C3'
}
foreach ($name in $hashes.Keys) {
    $target = Join-Path $directory $name
    if ((Test-Path -LiteralPath $target -PathType Leaf) -and
        (Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash -eq $hashes[$name]) {
        continue
    }
    $draft = Join-Path $directory "$name.download"
    try {
        Invoke-WebRequest "https://huggingface.co/PaddlePaddle/PP-DocLayout-S/resolve/$revision/$name" -OutFile $draft
        if ((Get-FileHash -LiteralPath $draft -Algorithm SHA256).Hash -ne $hashes[$name]) {
            throw "Unexpected SHA-256 for $name."
        }
        Move-Item -LiteralPath $draft -Destination $target -Force
    } finally {
        if (Test-Path -LiteralPath $draft -PathType Leaf) { Remove-Item -LiteralPath $draft }
    }
}
Write-Host "Local crop model ready at $directory"
