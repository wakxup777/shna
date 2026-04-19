#!/usr/bin/env bash
# install.sh - Install roo-proxy on Kali Linux (or any Debian-based system)
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV_DIR="${HOME}/.local/share/roo-proxy/venv"

echo "=== Roo Proxy Installer ==="
echo ""

# Check Python version
if ! command -v python3 &>/dev/null; then
    echo "[!] Python 3 not found. Installing..."
    sudo apt-get update && sudo apt-get install -y python3 python3-pip python3-venv
fi

PYTHON_VERSION=$(python3 -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')
echo "[*] Python version: ${PYTHON_VERSION}"

# Create virtual environment
echo "[*] Creating virtual environment at ${VENV_DIR}"
mkdir -p "$(dirname "${VENV_DIR}")"
python3 -m venv "${VENV_DIR}"

# Install the package
echo "[*] Installing roo-proxy..."
"${VENV_DIR}/bin/pip" install --upgrade pip
"${VENV_DIR}/bin/pip" install "${SCRIPT_DIR}"

# Create symlink in user path
BIN_DIR="${HOME}/.local/bin"
mkdir -p "${BIN_DIR}"
ln -sf "${VENV_DIR}/bin/roo-proxy" "${BIN_DIR}/roo-proxy"

# Check if ~/.local/bin is in PATH
if [[ ":${PATH}:" != *":${BIN_DIR}:"* ]]; then
    echo ""
    echo "[!] ${BIN_DIR} is not in your PATH."
    echo "    Add it with:  export PATH=\"\${HOME}/.local/bin:\${PATH}\""
    echo "    Or add that line to your ~/.bashrc / ~/.zshrc"
fi

echo ""
echo "[+] Installation complete!"
echo ""
echo "Quick start:"
echo "  roo-proxy init         # Generate config file"
echo "  roo-proxy status       # Check configuration"
echo "  roo-proxy start        # Start the proxy"
echo ""
echo "Then configure Roo Code to use: http://127.0.0.1:8080/v1"
