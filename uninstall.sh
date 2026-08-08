#!/bin/bash
# Remove Vector Actions widget
set -euo pipefail

PREFIX="${PREFIX:-/usr/local}"

if [[ "$(id -u)" -ne 0 ]]; then
  echo "Please run as root:  sudo ./uninstall.sh"
  exit 1
fi

echo "Stopping running instances..."
pkill -f '/lib/vector-quick-actions/vector-quick-actions.py' 2>/dev/null || true
pkill -f 'vector-quick-actions/vector-quick-actions.py' 2>/dev/null || true
sleep 0.3

echo "Removing files..."
rm -rf "$PREFIX/lib/vector-quick-actions"
rm -rf "$PREFIX/share/doc/vector-quick-actions"
rm -f "$PREFIX/share/applications/vector-quick-actions.desktop"
rm -f "$PREFIX/bin/vector-quick-actions"

if [[ -n "${SUDO_USER:-}" && "${SUDO_USER}" != "root" ]]; then
  UH="$(getent passwd "$SUDO_USER" | cut -d: -f6)"
  rm -f "$UH/.local/share/applications/vector-quick-actions.desktop"
  rm -f "$UH/.config/autostart/vector-quick-actions.desktop"
  echo "Left saved config/position in: $UH/.config/vector-quick-actions"
  echo "(delete that folder manually for a full cleanup)"
fi

echo "Uninstall complete."
