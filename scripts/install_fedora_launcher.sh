#!/usr/bin/env bash
set -euo pipefail

APP_ID="semantic-file-search"
APP_NAME="Semantic File Search"
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON_BIN="$PROJECT_DIR/.venv/bin/python"
APP_CMD="$PROJECT_DIR/.venv/bin/semantic-file-search"
DESKTOP_DIR="$HOME/.local/share/applications"
DESKTOP_FILE="$DESKTOP_DIR/${APP_ID}.desktop"

if [[ ! -x "$PYTHON_BIN" ]]; then
  echo "Missing python executable at: $PYTHON_BIN" >&2
  exit 1
fi

if [[ ! -x "$APP_CMD" ]]; then
  echo "Missing app command at: $APP_CMD" >&2
  echo "Run scripts/run_linux.sh first to create .venv and install dependencies." >&2
  exit 1
fi

mkdir -p "$DESKTOP_DIR"

cat > "$DESKTOP_FILE" <<EOF
[Desktop Entry]
Version=1.0
Type=Application
Name=$APP_NAME
Comment=Semantic search over your embedded files
Exec=$APP_CMD
Path=$PROJECT_DIR
Terminal=false
Categories=Utility;Search;
Keywords=semantic;search;files;embedding;
StartupNotify=true
EOF

chmod +x "$DESKTOP_FILE"

echo "Installed launcher: $DESKTOP_FILE"
echo "Now press Super and search for: $APP_NAME"
