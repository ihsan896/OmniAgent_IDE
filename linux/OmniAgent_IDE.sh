#!/usr/bin/env bash
# ==============================================================================
# OmniAgent_IDE - Smart Linux Launcher (linux/OmniAgent_IDE.sh)
# ==============================================================================
# Works seamlessly from both /opt/omniagent-ide (.deb install) and a source checkout.
# On read-only system installs, persistent data is written to ~/.local/share/OmniAgent_IDE.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ -f "$SCRIPT_DIR/main.py" ]; then
    APP_ROOT="$SCRIPT_DIR"
else
    APP_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
fi

if [ -n "${OMNIAGENT_DATA_DIR:-}" ]; then
    DATA_ROOT="$OMNIAGENT_DATA_DIR"
elif [ -w "$APP_ROOT" ]; then
    DATA_ROOT="$APP_ROOT"
else
    DATA_ROOT="${XDG_DATA_HOME:-$HOME/.local/share}/OmniAgent_IDE"
fi

OMNIAGENT_CORE_DEPS=(
    "PySide6>=6.5.0"
    "ollama>=0.4.0"
    "requests>=2.31.0"
    "beautifulsoup4>=4.12.0"
    "duckduckgo-search>=6.0.0"
    "psutil>=5.9.0"
    "Pygments>=2.17.0"
    "tenacity>=8.2.0"
    "openai>=1.14.0"
    "google-genai>=0.1.0"
)

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'

pause_exit() {
    local exit_code="${1:-1}"
    if [ -t 0 ] && [ "${OMNIAGENT_NO_PAUSE:-0}" != "1" ]; then
        echo -e "\n${YELLOW}Press [Enter] to close...${NC}"
        read -r
    fi
    exit "$exit_code"
}

echo -e "${GREEN}====================================================${NC}"
echo -e "${GREEN}  OMNIAGENT_IDE - Smart Linux Launcher${NC}"
echo -e "${GREEN}====================================================\n${NC}"

if [ "$EUID" -eq 0 ]; then
    echo -e "${YELLOW}[WARN] Running as root. A normal user session is recommended for GUI and file ownership.${NC}\n"
fi

echo -e "${YELLOW}[1/5] Checking Python Environment...${NC}"
if ! command -v python3 &> /dev/null; then
    echo -e "${RED}[ERR_PY_ENV] python3 not found. Run: sudo apt install -y python3 python3-pip python3-venv${NC}"
    pause_exit 1
fi

if [ -x "$APP_ROOT/venv/bin/python" ]; then
    VENV_PY="$APP_ROOT/venv/bin/python"
elif [ -x "$DATA_ROOT/venv/bin/python" ]; then
    VENV_PY="$DATA_ROOT/venv/bin/python"
else
    echo -e "Creating internal Python environment..."
    mkdir -p "$DATA_ROOT"
    python3 -m venv "$DATA_ROOT/venv" || {
        echo -e "${RED}[ERR_PY_ENV] Failed to create venv. Check python3-venv package.${NC}"
        pause_exit 1
    }
    VENV_PY="$DATA_ROOT/venv/bin/python"
fi

if ! "$VENV_PY" -c "import PySide6, ollama, requests, bs4, duckduckgo_search, psutil, pygments, tenacity, openai; from google import genai" &> /dev/null; then
    echo -e "Installing mandatory Python core dependencies..."
    "$VENV_PY" -m pip install "${OMNIAGENT_CORE_DEPS[@]}" --quiet || {
        echo -e "${RED}[ERR_PY_ENV] Could not install core dependencies. Check your internet connection.${NC}"
        pause_exit 1
    }
    echo -e "Installing optional OCR engine (non-fatal on Python 3.13)..."
    "$VENV_PY" -m pip install "rapidocr-onnxruntime>=1.3.0" --quiet 2>/dev/null || \
        "$VENV_PY" -m pip install rapidocr onnxruntime --quiet 2>/dev/null || \
        echo -e "${YELLOW}[WARN] Optional OCR package skipped (Python 3.13 compatibility; IDE runs normally).${NC}"
else
    echo -e "${GREEN}- Python core dependencies ready (offline compatible).${NC}"
fi
echo -e "${GREEN}[OK] Python environment ready.\n${NC}"

echo -e "${YELLOW}[2/5] Checking Ollama Service & Auto-Install...${NC}"
export PATH="$HOME/.local/bin:$HOME/.local/share/ollama/bin:$PATH"
OLLAMA_READY=0

install_ollama_linux_rootless() {
    local raw_arch ollama_arch=""
    raw_arch="$(uname -m)"
    case "$raw_arch" in
        x86_64|amd64) ollama_arch="amd64" ;;
        aarch64|arm64) ollama_arch="arm64" ;;
        *)
            echo -e "${YELLOW}[WARN] Unsupported Linux architecture (${raw_arch}); skipping automatic Ollama install.${NC}"
            return 1
            ;;
    esac

    if ! command -v curl &> /dev/null || ! command -v tar &> /dev/null; then
        echo -e "${YELLOW}[WARN] 'curl' and 'tar' are required for automatic Ollama installation.${NC}"
        return 1
    fi

    local install_dir="$HOME/.local/share/ollama"
    local bin_dir="$HOME/.local/bin"
    mkdir -p "$install_dir" "$bin_dir"

    local url_zst="https://ollama.com/download/ollama-linux-${ollama_arch}.tar.zst"
    local url_tgz="https://ollama.com/download/ollama-linux-${ollama_arch}.tgz"
    local tmp_archive=""
    local extracted=0

    echo -e "Ollama not found; installing rootlessly into ${install_dir}..."
    if command -v zstd &> /dev/null; then
        tmp_archive="$(mktemp /tmp/ollama-linux-XXXXXX.tar.zst)"
        if curl -fL --connect-timeout 10 --retry 2 -o "$tmp_archive" "$url_zst"; then
            if zstd -dc "$tmp_archive" | tar -xf - -C "$install_dir"; then
                extracted=1
            fi
        fi
        rm -f "$tmp_archive"
    fi

    if [ "$extracted" -ne 1 ]; then
        tmp_archive="$(mktemp /tmp/ollama-linux-XXXXXX.tgz)"
        if curl -fL --connect-timeout 10 --retry 2 -o "$tmp_archive" "$url_tgz"; then
            if tar -xzf "$tmp_archive" -C "$install_dir"; then
                extracted=1
            fi
        fi
        rm -f "$tmp_archive"
    fi

    if [ "$extracted" -ne 1 ]; then
        echo -e "${YELLOW}[WARN] Could not download Ollama archive (continuing in cloud/offline mode).${NC}"
        return 1
    fi

    local ollama_bin=""
    if [ -x "$install_dir/bin/ollama" ]; then
        ollama_bin="$install_dir/bin/ollama"
    elif [ -x "$install_dir/ollama" ]; then
        ollama_bin="$install_dir/ollama"
    fi

    if [ -z "$ollama_bin" ]; then
        return 1
    fi

    chmod +x "$ollama_bin" 2>/dev/null || true
    ln -sf "$ollama_bin" "$bin_dir/ollama"
    export PATH="$bin_dir:$install_dir/bin:$PATH"
    echo -e "${GREEN}[OK] Ollama installed rootlessly: ${bin_dir}/ollama -> ${ollama_bin}${NC}"
    return 0
}

if ! command -v ollama &> /dev/null && [ "${OMNIAGENT_SKIP_OLLAMA_INSTALL:-0}" != "1" ]; then
    install_ollama_linux_rootless || true
fi

if command -v ollama &> /dev/null; then
    if curl -s -m 2 http://127.0.0.1:11434 > /dev/null; then
        echo -e "${GREEN}[OK] Existing Ollama service active (127.0.0.1:11434).\n${NC}"
        OLLAMA_READY=1
    else
        export OLLAMA_NUM_PARALLEL=1
        export OLLAMA_MAX_LOADED_MODELS=1
        echo -e "Starting Ollama service in user session..."
        nohup ollama serve > /dev/null 2>&1 &
        for _i in 1 2 3 4 5 6 7 8; do
            if curl -s -m 2 http://127.0.0.1:11434 > /dev/null; then
                OLLAMA_READY=1
                break
            fi
            sleep 1
        done
        if [ "$OLLAMA_READY" -eq 1 ]; then
            echo -e "${GREEN}[OK] Ollama ready (127.0.0.1:11434).\n${NC}"
        else
            echo -e "${YELLOW}[WARN] Ollama not responding; cloud models remain available.\n${NC}"
        fi
    fi
else
    echo -e "${YELLOW}[WARN] Ollama not installed (cloud models remain available).\n${NC}"
fi

echo -e "${YELLOW}[3/5] Checking Unified Modelfile & Local Models...${NC}"
if [ "$OLLAMA_READY" -eq 1 ]; then
    ensure_unified_model() {
        local target_name="$1"
        local base_model="$2"
        local temp_val="$3"
        local ctx_val="$4"
        if ! ollama list 2>/dev/null | grep -qiE "^${base_model}(:| )"; then
            return 0
        fi
        if ! ollama list 2>/dev/null | grep -qE "^${target_name}(:| )"; then
            echo -e "- Building unified model: ${target_name} <- ${base_model}"
            (cd "$APP_ROOT" && "$VENV_PY" -m core.modelfile_builder "$target_name" "$base_model" "$temp_val" "$ctx_val") || \
                echo -e "${YELLOW}[WARN] Could not build ${target_name}.${NC}"
        fi
    }

    ensure_unified_model "qwen3.5-opt:4b" "qwen3.5:4b" "0.3" "16384"
    ensure_unified_model "qwen3.5-abliterated-opt:2b" "huihui_ai/qwen3.5-abliterated:2B" "0.3" "16384"
    ensure_unified_model "llama3.2-uncensored-opt:3b" "Beelzebub4883/llama-3.2-3b-uncensored" "0.4" "8192"
    ensure_unified_model "phi4-mini-opt" "phi4-mini" "0.2" "32768"
    ensure_unified_model "granite-opt:2b" "granite3.1-dense:2b" "0.1" "32768"
fi
echo -e "${GREEN}[OK] Unified Modelfile check complete.\n${NC}"

echo -e "${YELLOW}[4/5] Preparing Runtime Data Directories...${NC}"
mkdir -p "$DATA_ROOT/cache/chats" "$DATA_ROOT/logs"
chmod 700 "$DATA_ROOT/cache" "$DATA_ROOT/logs" 2>/dev/null || true
echo -e "${GREEN}[OK] Runtime data root: ${DATA_ROOT}\n${NC}"

echo -e "${GREEN}[5/5] Launching OmniAgent_IDE...${NC}"
"$VENV_PY" "$APP_ROOT/main.py" "$@"
APP_RC=$?
if [ "$APP_RC" -ne 0 ]; then
    echo -e "${RED}OmniAgent_IDE exited unexpectedly (code: $APP_RC).${NC}"
    pause_exit "$APP_RC"
fi
exit 0
