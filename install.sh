#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SERVER_DIR="$REPO_DIR/server"
VENV_DIR="$SERVER_DIR/.venv"
BIN_DIR="${HOME}/.local/bin"
LAUNCHER="$BIN_DIR/feltdeck"

echo "Installing Feltdeck from $REPO_DIR..."

if ! command -v python3 >/dev/null 2>&1; then
  echo "Error: python3 (>= 3.11) is required." >&2
  exit 1
fi

if command -v uv >/dev/null 2>&1; then
  echo "Syncing Python environment with uv..."
  (cd "$SERVER_DIR" && uv sync)
else
  echo "uv not found; setting up virtualenv with python3 -m venv..."
  python3 -m venv "$VENV_DIR"
  "$VENV_DIR/bin/pip" install --upgrade pip
  "$VENV_DIR/bin/pip" install -e "$SERVER_DIR"
fi

mkdir -p "$BIN_DIR"
cat > "$LAUNCHER" <<EOF
#!/bin/sh
exec "$VENV_DIR/bin/python" -m feltdeck "\$@"
EOF
chmod +x "$LAUNCHER"
echo "Installed launcher: $LAUNCHER"

add_path_if_missing() {
  local rc_file="$1"
  if [ -f "$rc_file" ] && ! grep -q '\.local/bin' "$rc_file"; then
    printf '\nexport PATH="$HOME/.local/bin:$PATH"\n' >> "$rc_file"
    echo "Added ~/.local/bin to PATH in $rc_file"
  fi
}

add_path_if_missing "${HOME}/.bashrc"
add_path_if_missing "${HOME}/.zshrc"

echo ""
echo "Feltdeck installed!"
echo "Open a new terminal (or run: export PATH=\"\$HOME/.local/bin:\$PATH\") and run:"
echo "  feltdeck"
