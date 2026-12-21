#!/usr/bin/env bash
# ==============================================================================
# OmniAgent_IDE — Single Universal Cross-Platform Launcher (run.sh)
# Supports: Linux, macOS, WSL, Windows Git Bash / MSYS2 / Cygwin
# ==============================================================================
set -euo pipefail

APP_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# ------------------------------------------------------------------------------
# 1. OS & Environment Detection
# ------------------------------------------------------------------------------
UNAME_S="$(uname -s 2>/dev/null || echo unknown)"
case "$UNAME_S" in
    MINGW*|MSYS*|CYGWIN*) OS_KIND="windows" ;;
    Darwin*)              OS_KIND="macos" ;;
    Linux*)
        if grep -qiE "(microsoft|wsl)" /proc/version 2>/dev/null; then
            OS_KIND="wsl"
        else
            OS_KIND="linux"
        fi
        ;;
    *) OS_KIND="unknown" ;;
esac

if [ -n "${OMNIAGENT_DATA_DIR:-}" ]; then
    DATA_ROOT="$OMNIAGENT_DATA_DIR"
elif [ -w "$APP_ROOT" ]; then
    DATA_ROOT="$APP_ROOT"
else
    case "$OS_KIND" in
        windows) DATA_ROOT="${LOCALAPPDATA:-$HOME/AppData/Local}/OmniAgent_IDE" ;;
        macos)   DATA_ROOT="$HOME/Library/Application Support/OmniAgent_IDE" ;;
        *)       DATA_ROOT="${XDG_DATA_HOME:-$HOME/.local/share}/OmniAgent_IDE" ;;
    esac
fi

mkdir -p "$DATA_ROOT/cache/chats" "$DATA_ROOT/loglar"
chmod 700 "$DATA_ROOT/cache" "$DATA_ROOT/loglar" 2>/dev/null || true

# ------------------------------------------------------------------------------
# 2. Resolve or Bootstrap Virtual Environment (.venv)
# ------------------------------------------------------------------------------
find_system_python() {
    if [ -n "${OMNIAGENT_PYTHON:-}" ] && command -v "$OMNIAGENT_PYTHON" >/dev/null 2>&1; then
        echo "$OMNIAGENT_PYTHON"
        return 0
    fi
    for cand in python3 python; do
        if command -v "$cand" >/dev/null 2>&1; then
            if "$cand" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
                echo "$cand"
                return 0
            fi
        fi
    done
    return 1
}

venv_python_path() {
    local vdir="$1"
    if [ -x "$vdir/bin/python" ]; then
        echo "$vdir/bin/python"
    elif [ -x "$vdir/Scripts/python.exe" ]; then
        echo "$vdir/Scripts/python.exe"
    elif [ -x "$vdir/Scripts/python" ]; then
        echo "$vdir/Scripts/python"
    else
        return 1
    fi
}

VENV_PY=""
if [ -n "${OMNIAGENT_PYTHON:-}" ] && [ -x "${OMNIAGENT_PYTHON}" ]; then
    VENV_PY="$OMNIAGENT_PYTHON"
elif VENV_PY="$(venv_python_path "$APP_ROOT/.venv" 2>/dev/null)"; then
    :
elif VENV_PY="$(venv_python_path "$APP_ROOT/venv" 2>/dev/null)"; then
    :
elif VENV_PY="$(venv_python_path "$DATA_ROOT/.venv" 2>/dev/null)"; then
    :
else
    SYS_PY="$(find_system_python || true)"
    if [ -z "$SYS_PY" ]; then
        echo "[ERR_PY_ENV] Python 3.10+ not found. Please install Python 3.10+ and re-run ./run.sh." >&2
        exit 1
    fi
    VENV_DIR="$DATA_ROOT/.venv"
    echo "[OmniAgent_IDE] Creating virtual environment at $VENV_DIR..."
    "$SYS_PY" -m venv "$VENV_DIR"
    VENV_PY="$(venv_python_path "$VENV_DIR")"
fi

# ------------------------------------------------------------------------------
# 3. Verify Core Dependencies (install from requirements.txt when missing)
# ------------------------------------------------------------------------------
if ! "$VENV_PY" -c "import importlib.util, PySide6, ollama, requests, bs4, psutil, pygments, tenacity, openai; from google import genai; assert importlib.util.find_spec('ddgs') or importlib.util.find_spec('duckduckgo_search')" >/dev/null 2>&1; then
    echo "[OmniAgent_IDE] Installing core dependencies from requirements.txt..."
    "$VENV_PY" -m pip install --upgrade pip --quiet || true
    "$VENV_PY" -m pip install -r "$APP_ROOT/requirements.txt"
    echo "[OmniAgent_IDE] Installing optional OCR backend (non-fatal)..."
    "$VENV_PY" -m pip install "rapidocr-onnxruntime>=1.3.0" --quiet 2>/dev/null || \
        "$VENV_PY" -m pip install rapidocr onnxruntime --quiet 2>/dev/null || true
fi

# ------------------------------------------------------------------------------
# 4. Optional Ollama Service Check (never blocks cloud-only usage)
# ------------------------------------------------------------------------------
if [ "${OMNIAGENT_SKIP_OLLAMA:-0}" != "1" ]; then
    export PATH="$HOME/.local/bin:$HOME/.local/share/ollama/bin:$PATH"
    if command -v ollama >/dev/null 2>&1; then
        if ! curl -sf -m 1 http://127.0.0.1:11434/api/tags >/dev/null 2>&1; then
            echo "[OmniAgent_IDE] Starting local Ollama service in background..."
            export OLLAMA_NUM_PARALLEL="${OLLAMA_NUM_PARALLEL:-1}"
            export OLLAMA_MAX_LOADED_MODELS="${OLLAMA_MAX_LOADED_MODELS:-1}"
            nohup ollama serve >"$DATA_ROOT/loglar/ollama.log" 2>&1 &
            for _i in 1 2 3 4 5; do
                if curl -sf -m 1 http://127.0.0.1:11434/api/tags >/dev/null 2>&1; then
                    break
                fi
                sleep 1
            done
        fi
    fi
fi

# ------------------------------------------------------------------------------
# 5. Launch OmniAgent_IDE
# ------------------------------------------------------------------------------
export OMNIAGENT_DATA_DIR="$DATA_ROOT"
exec "$VENV_PY" "$APP_ROOT/main.py" "$@"
