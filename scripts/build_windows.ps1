$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)
python -m pip install . "pyinstaller>=6.10,<7"
python -m PyInstaller --noconfirm --onefile --windowed --name pdf2tex --paths src `
    --add-data "src/pdf2tex/layout.tex:pdf2tex" --collect-data pypdfium2 `
    --collect-all pypdfium2_raw --collect-data rapidocr_onnxruntime `
    --collect-all customtkinter --collect-all tkinterdnd2 src/pdf2tex/gui.py
