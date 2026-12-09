#!/usr/bin/env bash
# ==============================================================================
# OmniAgent_IDE - Standalone Native Debian (.deb) Package Builder (linux/build_deb.sh)
# ==============================================================================
# Output : linux/omniagent-ide_2.0.0_amd64.deb
# Install: Double-click (GDebi / Software Center) or `sudo dpkg -i linux/omniagent-ide_2.0.0_amd64.deb`
# Once installed, the extracted archive / source folder can be safely deleted.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

PKG_NAME="omniagent-ide"
VERSION="${OMNIAGENT_VERSION:-2.0.0}"
RAW_ARCH="$(dpkg --print-architecture 2>/dev/null || uname -m)"
case "$RAW_ARCH" in
    amd64|x86_64) ARCH="amd64" ;;
    arm64|aarch64) ARCH="arm64" ;;
    *) ARCH="$RAW_ARCH" ;;
esac

if ! command -v dpkg-deb &> /dev/null; then
    echo "[ERROR] 'dpkg-deb' not found. Install the dpkg / dpkg-dev package."
    exit 1
fi

STAGE_TMP="$(mktemp -d /tmp/omniagent-deb-XXXXXX)"
trap 'rm -rf "$STAGE_TMP"' EXIT

BUILD_ROOT="$STAGE_TMP/${PKG_NAME}_${VERSION}_${ARCH}"
OUT_DEB="$SCRIPT_DIR/${PKG_NAME}_${VERSION}_${ARCH}.deb"

mkdir -p "$BUILD_ROOT/DEBIAN" \
         "$BUILD_ROOT/opt/omniagent-ide/linux" \
         "$BUILD_ROOT/usr/bin" \
         "$BUILD_ROOT/usr/share/applications" \
         "$BUILD_ROOT/usr/share/icons/hicolor/256x256/apps" \
         "$BUILD_ROOT/usr/share/icons/hicolor/scalable/apps"

echo "[1/4] Staging application files into /opt/omniagent-ide..."
cp -a "$REPO_ROOT/main.py" "$REPO_ROOT/LICENSE" "$REPO_ROOT/README.md" \
      "$BUILD_ROOT/opt/omniagent-ide/"

# Embed mandatory Python core dependency list directly inside the installed package
# (Optional OCR engine is installed non-fatally in postinst for Python 3.13 compatibility)
cat << 'EOF' > "$BUILD_ROOT/opt/omniagent-ide/requirements.txt"
PySide6>=6.5.0
ollama>=0.4.0
requests>=2.31.0
beautifulsoup4>=4.12.0
duckduckgo-search>=6.0.0
psutil>=5.9.0
Pygments>=2.17.0
tenacity>=8.2.0
openai>=1.14.0
google-genai>=0.1.0
EOF

for sub in assets core modelfiles tools ui utils; do
    if [ -d "$REPO_ROOT/$sub" ]; then
        cp -a "$REPO_ROOT/$sub" "$BUILD_ROOT/opt/omniagent-ide/"
    fi
done

cp -a "$SCRIPT_DIR/OmniAgent_IDE.sh" "$BUILD_ROOT/opt/omniagent-ide/linux/OmniAgent_IDE.sh"
chmod 755 "$BUILD_ROOT/opt/omniagent-ide/main.py" "$BUILD_ROOT/opt/omniagent-ide/linux/OmniAgent_IDE.sh"

# Ensure no compiled bytecode or transient files enter the .deb package
find "$BUILD_ROOT/opt/omniagent-ide" -type d -name "__pycache__" -exec rm -rf {} +
find "$BUILD_ROOT/opt/omniagent-ide" -type f -name "*.py[co]" -delete

echo "[2/4] Installing /usr/bin/omniagent, Application Menu entry and icons..."
cat << 'EOF' > "$BUILD_ROOT/usr/bin/omniagent"
#!/usr/bin/env bash
APP_DIR="/opt/omniagent-ide"
export OMNIAGENT_NO_PAUSE=1

if [ $# -eq 0 ]; then
    exec "$APP_DIR/linux/OmniAgent_IDE.sh" --workspace "$PWD"
fi

case "$1" in
    -*)
        exec "$APP_DIR/linux/OmniAgent_IDE.sh" "$@"
        ;;
    *)
        if [ -d "$1" ]; then
            TARGET_DIR="$(cd "$1" && pwd)"
            shift
            exec "$APP_DIR/linux/OmniAgent_IDE.sh" --workspace "$TARGET_DIR" "$@"
        else
            exec "$APP_DIR/linux/OmniAgent_IDE.sh" "$@"
        fi
        ;;
esac
EOF
chmod 755 "$BUILD_ROOT/usr/bin/omniagent"

cat << 'EOF' > "$BUILD_ROOT/usr/share/applications/omniagent-ide.desktop"
[Desktop Entry]
Type=Application
Name=OmniAgent_İDE
GenericName=AI Cybersecurity & Engineering IDE
Comment=Open-Source Hybrid Local & Cloud AI IDE with MCP Support
Exec=/usr/bin/omniagent %f
Icon=omniagent-ide
Terminal=false
Categories=Development;IDE;Security;
StartupNotify=true
EOF
chmod 644 "$BUILD_ROOT/usr/share/applications/omniagent-ide.desktop"

if [ -f "$REPO_ROOT/assets/omniagent_ide.png" ]; then
    install -m 644 "$REPO_ROOT/assets/omniagent_ide.png" \
        "$BUILD_ROOT/usr/share/icons/hicolor/256x256/apps/omniagent-ide.png"
fi
if [ -f "$REPO_ROOT/assets/omniagent_ide.svg" ]; then
    install -m 644 "$REPO_ROOT/assets/omniagent_ide.svg" \
        "$BUILD_ROOT/usr/share/icons/hicolor/scalable/apps/omniagent-ide.svg"
fi

echo "[3/4] Writing DEBIAN/control, postinst (venv + Menu + Desktop shortcut) and postrm..."
INSTALLED_KB="$(du -sk "$BUILD_ROOT/opt/omniagent-ide" | cut -f1)"
cat << EOF > "$BUILD_ROOT/DEBIAN/control"
Package: ${PKG_NAME}
Version: ${VERSION}
Section: devel
Priority: optional
Architecture: ${ARCH}
Installed-Size: ${INSTALLED_KB}
Depends: python3 (>= 3.10), python3-venv, python3-pip, curl, tar, libxcb-cursor0, libgl1, libegl1, libxkbcommon-x11-0
Maintainer: OmniAgent_IDE Contributors <maintainers@omniagent-ide.local>
Homepage: https://github.com/omniagent-ide/OmniAgent_IDE
Description: Open-Source Hybrid Local & Cloud AI IDE
 OmniAgent_IDE is a standalone PySide6 desktop AI IDE for software engineering,
 cybersecurity research, and reverse engineering featuring universal MCP
 (stdio & HTTP-SSE), 10 AI providers, auto-detecting + Add Key, hardware-aware
 local Ollama recommendations, and Turbo / Full Ask / Read-Only execution modes.
EOF

cat << 'EOF' > "$BUILD_ROOT/DEBIAN/postinst"
#!/usr/bin/env bash
set -e

APP_DIR="/opt/omniagent-ide"
MENU_DESKTOP="/usr/share/applications/omniagent-ide.desktop"

resolve_target_user() {
    if [ -n "${SUDO_USER:-}" ] && [ "$SUDO_USER" != "root" ]; then
        echo "$SUDO_USER"
        return 0
    fi
    if [ -n "${PKEXEC_UID:-}" ] && [ "$PKEXEC_UID" != "0" ]; then
        getent passwd "$PKEXEC_UID" | cut -d: -f1
        return 0
    fi
    awk -F: '$3 >= 1000 && $3 < 65000 && $7 !~ /(nologin|false)$/ { print $1; exit }' /etc/passwd || true
}

if [ "$1" = "configure" ]; then
    chmod 755 "$APP_DIR/main.py" "$APP_DIR/linux/OmniAgent_IDE.sh" /usr/bin/omniagent || true

    # 1. Create standalone Python environment in /opt/omniagent-ide/venv
    if command -v python3 >/dev/null 2>&1 && [ ! -x "$APP_DIR/venv/bin/python" ]; then
        echo "[OmniAgent_IDE] Initializing standalone Python environment in $APP_DIR/venv..."
        python3 -m venv "$APP_DIR/venv" || true
        if [ -x "$APP_DIR/venv/bin/python" ]; then
            "$APP_DIR/venv/bin/python" -m pip install --no-input -r "$APP_DIR/requirements.txt" --quiet || \
                echo "[OmniAgent_IDE] Note: Core dependencies will install automatically on first online launch."
            "$APP_DIR/venv/bin/python" -m pip install --no-input "rapidocr-onnxruntime>=1.3.0" --quiet 2>/dev/null || \
                "$APP_DIR/venv/bin/python" -m pip install --no-input rapidocr onnxruntime --quiet 2>/dev/null || true
        fi
    fi

    TARGET_USER="$(resolve_target_user)"
    if [ -n "$TARGET_USER" ] && id "$TARGET_USER" >/dev/null 2>&1; then
        TARGET_HOME="$(getent passwd "$TARGET_USER" | cut -d: -f6)"
        TARGET_UID="$(id -u "$TARGET_USER")"
        TARGET_GID="$(id -g "$TARGET_USER")"

        # 2. Install executable Desktop shortcut (xdg-user-dir DESKTOP -> ~/Desktop or localized folder)
        DESKTOP_DIR=""
        if command -v xdg-user-dir >/dev/null 2>&1; then
            DESKTOP_DIR="$(su - "$TARGET_USER" -c 'xdg-user-dir DESKTOP' 2>/dev/null || true)"
        fi
        if [ -z "$DESKTOP_DIR" ] || [ ! -d "$DESKTOP_DIR" ]; then
            if [ -d "$TARGET_HOME/Desktop" ]; then
                DESKTOP_DIR="$TARGET_HOME/Desktop"
            elif [ -d "$TARGET_HOME/Masaüstü" ]; then
                DESKTOP_DIR="$TARGET_HOME/Masaüstü"
            fi
        fi

        if [ -n "$DESKTOP_DIR" ] && [ -d "$DESKTOP_DIR" ] && [ -f "$MENU_DESKTOP" ]; then
            SHORTCUT="$DESKTOP_DIR/OmniAgent_IDE.desktop"
            cp -f "$MENU_DESKTOP" "$SHORTCUT"
            chown "${TARGET_UID}:${TARGET_GID}" "$SHORTCUT" || true
            chmod 755 "$SHORTCUT" || true
            if command -v gio >/dev/null 2>&1; then
                su - "$TARGET_USER" -c "DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/${TARGET_UID}/bus gio set '${SHORTCUT}' metadata::trusted true" >/dev/null 2>&1 || true
            fi
        fi

        # 3. Configure Turbo mode privilege bridge while keeping GUI & user data user-owned
        if [ -x "$APP_DIR/venv/bin/python" ]; then
            SUDOERS_FILE="/etc/sudoers.d/omniagent-ide"
            REAL_PY="$(readlink -f "$APP_DIR/venv/bin/python" 2>/dev/null || echo "$APP_DIR/venv/bin/python")"
            TMP_SUDO="$(mktemp)"
            cat << S_EOF > "$TMP_SUDO"
# OmniAgent_IDE Turbo Mode Privilege Bridge (GUI & user data remain user-owned)
$TARGET_USER ALL=(root) NOPASSWD: /bin/bash, $APP_DIR/venv/bin/python, $REAL_PY
S_EOF
            chmod 440 "$TMP_SUDO"
            if command -v visudo >/dev/null 2>&1 && visudo -cf "$TMP_SUDO" >/dev/null 2>&1; then
                install -m 440 -o root -g root "$TMP_SUDO" "$SUDOERS_FILE"
            fi
            rm -f "$TMP_SUDO"
        fi
    fi

    if command -v update-desktop-database >/dev/null 2>&1; then
        update-desktop-database -q /usr/share/applications || true
    fi
    if command -v gtk-update-icon-cache >/dev/null 2>&1; then
        gtk-update-icon-cache -q -t -f /usr/share/icons/hicolor || true
    fi
fi
exit 0
EOF
chmod 755 "$BUILD_ROOT/DEBIAN/postinst"

cat << 'EOF' > "$BUILD_ROOT/DEBIAN/postrm"
#!/usr/bin/env bash
set -e

if [ "$1" = "purge" ] || [ "$1" = "remove" ]; then
    rm -f /etc/sudoers.d/omniagent-ide
    # Clean up Desktop shortcuts created for local users
    while IFS=: read -r uname _ uid _ _ uhome _; do
        if [ "$uid" -ge 1000 ] && [ "$uid" -lt 65000 ] && [ -d "$uhome" ]; then
            rm -f "$uhome/Desktop/OmniAgent_IDE.desktop" "$uhome/Masaüstü/OmniAgent_IDE.desktop"
            if command -v xdg-user-dir >/dev/null 2>&1; then
                ddir="$(su - "$uname" -c 'xdg-user-dir DESKTOP' 2>/dev/null || true)"
                if [ -n "$ddir" ] && [ -f "$ddir/OmniAgent_IDE.desktop" ]; then
                    rm -f "$ddir/OmniAgent_IDE.desktop"
                fi
            fi
        fi
    done < /etc/passwd || true
fi

if [ "$1" = "purge" ]; then
    rm -rf /opt/omniagent-ide/venv
fi

if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database -q /usr/share/applications || true
fi
exit 0
EOF
chmod 755 "$BUILD_ROOT/DEBIAN/postrm"

echo "[4/4] Building standalone Debian package -> ${OUT_DEB}"
dpkg-deb --root-owner-group --build "$BUILD_ROOT" "$OUT_DEB"
echo "[OK] Built native .deb package: ${OUT_DEB}"
