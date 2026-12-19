param([string]$Python = "")
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)

function Resolve-Python {
    param([string]$Requested)
    $candidates = @()
    if ($Requested) { $candidates += ,@($Requested) }
    $venv = Join-Path (Get-Location) ".venv\Scripts\python.exe"
    if (Test-Path $venv) { $candidates += ,@($venv) }
    if (Get-Command py -ErrorAction SilentlyContinue) { $candidates += ,@("py", "-3.12") }
    $candidates += ,@("python")
    foreach ($candidate in $candidates) {
        $exe = $candidate[0]
        $prefix = @()
        if ($candidate.Length -gt 1) { $prefix = $candidate[1..($candidate.Length - 1)] }
        try {
            $version = & $exe @prefix -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
            if ($LASTEXITCODE -eq 0 -and $version -match '^3\.(10|11|12)$') {
                return @{ Exe = $exe; Prefix = $prefix; Version = $version }
            }
        } catch {
        }
    }
    throw "Python 3.10-3.12 is required. Pass -Python <path> to choose an interpreter."
}

$resolved = Resolve-Python $Python
$pythonExe = $resolved.Exe
$pythonPrefix = $resolved.Prefix
Write-Host "Using Python $($resolved.Version): $pythonExe"

& $pythonExe @pythonPrefix -m pip install -e . "pyinstaller>=6.10,<7"
if ($LASTEXITCODE -ne 0) { throw "pip install failed" }

& $pythonExe @pythonPrefix -m PyInstaller --noconfirm --onefile --windowed --name pdf2tex --paths src `
    --icon "src/pdf2tex/assets/icon.ico" `
    --add-data "src/pdf2tex/layout.tex:pdf2tex" `
    --add-data "src/pdf2tex/assets:pdf2tex/assets" `
    --collect-submodules pdf2tex `
    --collect-data pypdfium2 --collect-all pypdfium2_raw --collect-data rapidocr_onnxruntime `
    --collect-all customtkinter --collect-all tkinterdnd2 src/pdf2tex/gui.py
if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed" }
Write-Host "Built dist\pdf2tex.exe"
