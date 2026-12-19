#!/usr/bin/env bash
# Build dist/pdf2tex.app on macOS. Run from any directory:
#   PYTHON=python3.12 ./scripts/build_macos.sh
set -euo pipefail

cd "$(dirname "$0")/.."
PYTHON="${PYTHON:-python3.12}"

"$PYTHON" -m pip install -e . "pyinstaller>=6.10,<7"
"$PYTHON" -m PyInstaller --noconfirm --windowed --name pdf2tex \
    --osx-bundle-identifier org.pdf2tex.app --paths src \
    --icon "src/pdf2tex/assets/icon.icns" \
    --add-data "src/pdf2tex/layout.tex:pdf2tex" \
    --add-data "src/pdf2tex/assets:pdf2tex/assets" \
    --collect-submodules pdf2tex \
    --collect-data pypdfium2 --collect-all pypdfium2_raw \
    --collect-data rapidocr_onnxruntime \
    --collect-all customtkinter --collect-all tkinterdnd2 src/pdf2tex/gui.py

# Ad-hoc signature for local use; distribution outside this Mac needs Developer ID signing and notarization.
codesign --force --deep --sign - dist/pdf2tex.app
