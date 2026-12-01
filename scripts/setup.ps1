param(
    [string]$Python = 'python',
    [switch]$SkipCropModel
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$environment = Join-Path $root '.venv'
$venvPython = Join-Path $environment 'Scripts/python.exe'
if (-not (Test-Path -LiteralPath $venvPython -PathType Leaf)) {
    if (-not (Get-Command $Python -ErrorAction SilentlyContinue)) {
        throw 'Install 64-bit Python 3.13 and add it to PATH, or pass its executable path with -Python.'
    }
    & $Python -c 'import sys; sys.exit(sys.version_info < (3, 11))'
    if ($LASTEXITCODE -ne 0) { throw 'Hermes requires Python 3.11 or later.' }
    & $Python -m venv $environment
    if ($LASTEXITCODE -ne 0) { throw 'Could not create the Hermes Python environment.' }
}

$tools = Join-Path $root 'tools'
$poppler = Join-Path $tools 'poppler'
$executables = @('pdfinfo.exe', 'pdftohtml.exe', 'pdftoppm.exe')
$missing = $executables | Where-Object {
    -not (Test-Path -LiteralPath (Join-Path $poppler "Library/bin/$_") -PathType Leaf)
}
if ($missing) {
    $release = '26.09.0-0'
    $sha256 = '7a6f256a0ddf7536182246a5733331bf4677cbcc34f4663774947ad34556c8d0'
    $temp = Join-Path $tools ("poppler-setup-" + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $temp -Force | Out-Null
    try {
        $archive = Join-Path $temp 'poppler.zip'
        $url = "https://github.com/oschwartz10612/poppler-windows/releases/download/v$release/Release-$release.zip"
        Write-Host "Downloading Poppler $release..."
        Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile $archive
        if ((Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash -ne $sha256) {
            throw 'The Poppler archive failed its SHA-256 check.'
        }
        Expand-Archive -LiteralPath $archive -DestinationPath $temp
        $package = Join-Path $temp 'poppler-26.09.0'
        foreach ($name in $executables) {
            if (-not (Test-Path -LiteralPath (Join-Path $package "Library/bin/$name") -PathType Leaf)) {
                throw "The Poppler archive is missing $name."
            }
        }
        if (Test-Path -LiteralPath $poppler -PathType Container) {
            Get-ChildItem -LiteralPath $package | Copy-Item -Destination $poppler -Recurse -Force
        } else {
            Move-Item -LiteralPath $package -Destination $poppler
        }
    } finally {
        $resolved = (Resolve-Path -LiteralPath $temp).Path
        if ($resolved -eq $temp) { Remove-Item -LiteralPath $resolved -Recurse -Force }
    }
}

if (-not $SkipCropModel) {
    & (Join-Path $PSScriptRoot 'install-crop-model.ps1')
}

Write-Host 'Hermes is ready. From the repository directory, run .\.venv\Scripts\python.exe -m hermes serve'
