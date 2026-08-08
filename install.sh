#!/bin/bash
# Install Vector Actions floating widget (Debian / Ubuntu / Raspberry Pi OS / labwc / Wayland)
set -euo pipefail

PREFIX="${PREFIX:-/usr/local}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [[ "$(id -u)" -ne 0 ]]; then
  echo "Please run as root:  sudo ./install.sh"
  exit 1
fi

if [[ -n "${SUDO_USER:-}" && "${SUDO_USER}" != "root" ]]; then
  TARGET_USER="$SUDO_USER"
else
  TARGET_USER="${INSTALL_USER:-}"
  if [[ -z "$TARGET_USER" ]]; then
    echo "Could not detect non-root user. Run:"
    echo "  sudo INSTALL_USER=yourusername ./install.sh"
    exit 1
  fi
fi

if ! id "$TARGET_USER" &>/dev/null; then
  echo "User not found: $TARGET_USER"
  exit 1
fi

TARGET_GROUP="$(id -gn "$TARGET_USER")"
TARGET_HOME="$(getent passwd "$TARGET_USER" | cut -d: -f6)"

echo "=== Vector Actions installer ==="
echo "  User:   $TARGET_USER"
echo "  Home:   $TARGET_HOME"
echo "  Prefix: $PREFIX"
echo

export DEBIAN_FRONTEND=noninteractive
if command -v apt-get >/dev/null 2>&1; then
  echo "Installing dependencies..."
  apt-get update -qq
  apt-get install -y -qq \
    python3 \
    python3-gi \
    python3-cairo \
    gir1.2-gtk-3.0 \
    gir1.2-gdk-3.0 \
    gir1.2-gdkpixbuf-2.0 \
    gir1.2-gtklayershell-0.1 \
    libgtk-layer-shell0 \
    >/dev/null || {
      echo "Note: retrying with minimal package set..."
      apt-get install -y -qq \
        python3 python3-gi python3-cairo \
        gir1.2-gtk-3.0 \
        libgtk-layer-shell0 2>/dev/null || true
    }
else
  echo "Warning: apt-get not found. Install manually:"
  echo "  python3-gi python3-cairo gir1.2-gtk-3.0 gir1.2-gtklayershell-0.1"
fi

LIBDIR="$PREFIX/lib/vector-quick-actions"
DOCDIR="$PREFIX/share/doc/vector-quick-actions"
APPDIR="$PREFIX/share/applications"
CFGDIR="$TARGET_HOME/.config/vector-quick-actions"

echo "Installing files..."
install -d "$LIBDIR" "$DOCDIR" "$APPDIR" \
  "$TARGET_HOME/.config/autostart" \
  "$TARGET_HOME/.local/share/applications" \
  "$CFGDIR"

install -m 755 "$SCRIPT_DIR/bin/vector-quick-actions.py" "$LIBDIR/vector-quick-actions.py"
install -m 644 "$SCRIPT_DIR/bin/config.example.json" "$LIBDIR/config.example.json"
install -m 644 "$SCRIPT_DIR/README.md" "$DOCDIR/README.md"
install -m 644 "$SCRIPT_DIR/LICENSE" "$DOCDIR/LICENSE" 2>/dev/null || true
install -m 644 "$SCRIPT_DIR/VERSION" "$DOCDIR/VERSION" 2>/dev/null || true
install -m 644 "$SCRIPT_DIR/QUICKSTART.txt" "$DOCDIR/QUICKSTART.txt" 2>/dev/null || true

# Seed user config only if missing (never overwrite serial/host).
# Do not copy a placeholder serial — real Vector robot serial number comes from
# sdk_config.ini or the user setting "serial" themselves.
if [[ ! -f "$CFGDIR/config.json" ]]; then
  cat > "$CFGDIR/config.json" <<'CFG'
{
  "host": "http://127.0.0.1:8080"
}
CFG
  chmod 644 "$CFGDIR/config.json"
fi

sed -e "s|@PREFIX@|$PREFIX|g" \
  "$SCRIPT_DIR/desktop/vector-quick-actions.desktop.in" \
  > "$APPDIR/vector-quick-actions.desktop"
chmod 644 "$APPDIR/vector-quick-actions.desktop"

install -m 644 "$APPDIR/vector-quick-actions.desktop" \
  "$TARGET_HOME/.local/share/applications/vector-quick-actions.desktop"
install -m 644 "$APPDIR/vector-quick-actions.desktop" \
  "$TARGET_HOME/.config/autostart/vector-quick-actions.desktop"

chown -R "$TARGET_USER:$TARGET_GROUP" \
  "$CFGDIR" \
  "$TARGET_HOME/.local/share/applications/vector-quick-actions.desktop" \
  "$TARGET_HOME/.config/autostart/vector-quick-actions.desktop"

# PATH wrapper
install -d "$PREFIX/bin"
cat > "$PREFIX/bin/vector-quick-actions" <<EOF
#!/bin/bash
exec /usr/bin/python3 "$LIBDIR/vector-quick-actions.py" "\$@"
EOF
chmod 755 "$PREFIX/bin/vector-quick-actions"

if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "$APPDIR" 2>/dev/null || true
  update-desktop-database "$TARGET_HOME/.local/share/applications" 2>/dev/null || true
fi

echo
echo "=== Install complete ==="
echo "Start now:"
echo "  sudo -u $TARGET_USER $PREFIX/bin/vector-quick-actions &"
echo "  # or: Applications → Vector Actions"
echo
echo "The floating pill appears only when Vector is online (engine stats on :8888)."
echo "Click it for: Explore, Listen for Beat, Sleep, Fetch Cube, Go Home, Hey Vector."
echo
echo "Config: $CFGDIR/config.json"
echo "  host   — wire-pod URL (default http://127.0.0.1:8080)"
echo "  serial — Vector robot serial number (auto-read from ~/.anki_vector/sdk_config.ini if omitted)"
echo "Optional IP override: echo YOUR_IP > $CFGDIR/ip.txt"
echo

# Hint about wire-pod
if systemctl cat wire-pod.service &>/dev/null; then
  echo "Found systemd unit: wire-pod.service ✓"
else
  echo "NOTE: wire-pod.service was NOT found."
  echo "  This widget needs wire-pod’s HTTP API to send actions."
  echo "  Install wire-pod first, e.g. from:"
  echo "    https://github.com/kercre123/wire-pod/releases"
fi
echo

# Start if a graphical session is available
if [[ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]]; then
  if ! pgrep -u "$TARGET_USER" -f 'vector-quick-actions\.py' >/dev/null 2>&1; then
    echo "Starting Vector Actions for $TARGET_USER..."
    sudo -u "$TARGET_USER" env \
      DISPLAY="${DISPLAY:-:0}" \
      WAYLAND_DISPLAY="${WAYLAND_DISPLAY:-wayland-0}" \
      XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u "$TARGET_USER")}" \
      "$PREFIX/bin/vector-quick-actions" >/dev/null 2>&1 &
    echo "Started (background)."
  else
    echo "Already running for $TARGET_USER."
  fi
fi
