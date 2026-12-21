# OmniAgent_IDE — Uncensored & Unfiltered Hybrid AI IDE

[![Version](https://img.shields.io/badge/version-v2.1.0-0E639C?style=flat-square)](https://github.com/ihsan896/OmniAgent_IDE)
[![Python](https://img.shields.io/badge/python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![PySide6](https://img.shields.io/badge/UI-PySide6%20(Qt%206)-41CD52?style=flat-square&logo=qt&logoColor=white)](https://doc.qt.io/qtforpython-6/)
[![License: MIT](https://img.shields.io/badge/license-MIT-4EC9B0?style=flat-square)](LICENSE)
[![CI](https://github.com/ihsan896/OmniAgent_IDE/actions/workflows/ci.yml/badge.svg)](https://github.com/ihsan896/OmniAgent_IDE/actions/workflows/ci.yml)

**OmniAgent_IDE** is an open-source, zero-censorship hybrid **local (Ollama) + cloud (10 providers)** desktop AI IDE built with PySide6 for **software engineering, cybersecurity research, reverse engineering, and systems programming**.

Attach OmniAgent_IDE directly to **any project folder on your host PC** to inspect, search, patch, run terminal commands, analyze memory, and connect external MCP servers — while all IDE runtime state (`cache/`, `loglar/`, API keys, chats, checkpoints, blueprints, and settings) stays strictly isolated from your target repository.

---

## What's New & Core Highlights (`v2.1.0`)

### 1. Real Multi-Provider Thinking / Effort Engine
- Effort slider (`Low` / `Medium` / `High` / `Max`) directly drives native provider reasoning:
  - **Groq (`qwen3`, `deepseek-r1`, `gpt-oss`), OpenRouter & OpenAI:** `reasoning_effort` (`none` / `low` / `medium` / `high`), automatic completion token floors (`2048` / `4096` / `8192`), and streaming `delta.reasoning` / `reasoning_content` capture (with Groq `qwen3` native-tools conflict mitigation).
  - **Google Gemini (2.5+):** `ThinkingConfig(thinking_budget=...)` with `part.thought` streaming.
  - **Anthropic (Claude 3.7 / 4):** Extended `thinking` budgets.
  - **Local Ollama:** Native `think=False/True` control with single parametric `modelfiles/omni_base.Modelfile`.
- Live streaming visually separates `[thinking]` and `[answer]` phases with an instant **`⏹ Stop`** button.

### 2. Smart `+ Add Key`, OpenRouter Free/Paid Tier Detection & Zero-Cost `429` Resilience
- Paste any API key (`Ctrl+Shift+K`): whitespace and `Bearer ` prefixes are auto-sanitized, known key prefixes (`sk-or-v1-`, `gsk_`, `AIza`, `sk-ant-`, `xai-`, `sk-proj-`, `sk-`) are classified instantly, and unknown providers are probed in parallel (`3.5s` timeout).
- **OpenRouter Free / Paid Tier Intelligence:** Queries `/auth/key` to detect **Free Tier** vs **Paid Tier**, prepends **`openrouter/free` (Auto Free Router)** at the top, defaults free keys to `:free` / zero-priced models (with an optional **`Show Paid Models`** toggle), retries `:free` HTTP `429` responses strictly with zero-cost `openrouter/free` failover + cancelable `Retry-After` backoff (never falling back to paid models), and parses `error.metadata.raw` / `provider_name` / `X-RateLimit-*` to distinguish **upstream provider saturation** from **account quota limits**.
- **Google AI Studio (`AIza`) Compatibility:** Follows `nextPageToken` pagination, handles restricted-key `403` fallbacks, and adapts `gemma-*` models automatically.

### 3. Live `🧠 Memory & Context` (`Ctrl+E`), `🗑️` Direct Delete & Zero-Ghost Start
- **Zero-Ghost Clean Start:** First launch never seeds unkeyed cloud models or missing local models — it auto-discovers only actually installed local Ollama models (or starts cleanly empty `[]`), and auto-prunes legacy unconfigured `builtin-*` entries on startup.
- **Live `🧠` Editor (`Ctrl+E`):** Adjust the active model's **Context Window (`8K`–`1M` presets)**, **Temperature**, persistent **`Model Memory`**, and **Custom System Prompt** live without restarting, including a read-only **Effective System Prompt** preview.
- **One-Click Cleanup:** Delete the active model directly via **`🗑️`** beside the model selector (or right-click), multi-select delete in `Models`, or run **`Tools ▾ → Prune Ghost Models`**.

### 4. Streamlined 3-Tab UI & 3 Clean Execution Modes
- **3 Focused Workspace Tabs:**
  - **`💬 Chat`** *(default focus)* — Live token streaming, `[thinking]` / `[answer]` blocks, active **`⏹ Stop`** button, and clean `@<rel_path>` references when double-clicking files in the left **Workspace** tree.
  - **`📋 Activity`** — Noise-free lifecycle timeline (filters out raw streaming deltas) with a 1-line guide bar, colored **Unified Diff Preview**, and conflict-aware **`↩ Rollback`** powered by task-scoped `CheckpointStore`.
  - **`💻 Terminal`** — Embedded interruptible command/output console synced with `execute_terminal` (auto-locked in `Read-Only` mode).
- **3 Execution Modes (always English across all locales):**
  - **`Turbo`** — Fully autonomous execution across all enabled built-in and MCP tools.
  - **`Full Ask`** — Supervised execution with thread-safe modal diff & approval dialog before writes, patches, terminal commands, memory reads, or mutating MCP tools.
  - **`Read-Only`** — Dual-layer read-only lock: mutating schemas are stripped from the prompt and hard-blocked at the execution gate.

### 5. Spacious 3-Tab Live `Settings` Center & Instant `EN ⇄ TR` Switching
- **Categorized Live Settings (`Ctrl+,`):** **Appearance & Language** (4 themes including full `Light Clean` support, UI/Code fonts & live preview), **AI & Execution** (default effort, default mode, auto-verify, local Ollama tuning), and **Shortcuts & System** (active shortcuts, isolated paths, OOBE & Factory Reset).
- **Zero-Restart Live Updates:** Changes apply immediately across every widget (and **Cancel** cleanly rolls back). Switch the entire interface between **English (`EN`)** and **Türkçe (`TR`)** in one click via the **`🌐 EN / TR`** toolbar button (`389` matched keys, zero leaks).

### 6. Live Universal MCP (`stdio` & `HTTP-SSE`), `loglar/` Security & Diagnostics
- **Universal MCP Client (`Ctrl+K`):** Real JSON-RPC 2.0 `stdio` (`shell=False`, NDJSON + `Content-Length`) and `HTTP-SSE` (`Mcp-Session-Id`) with lazy auto-discovery (`ensure_discovered()`), schema validation, per-tool permissions, clean process teardown, and one-click security templates (**Ghidra**, **Frida**, **Radare2**, **HexStrike AI**, **WireMCP**).
- **3-Layer Extensibility:** Prompt-only `SKILL.md` skills + SHA-256 / zip-slip verified Add-ons + MCP unified under `core/extensions_manager.py`.
- **Security & Observability:** Automatic secret-redacting rotating runtime logs (`loglar/omniagent_ide.log`), OS `keyring` vault with automatic `chmod 600` `cache/keys.json` fallback, atomic file I/O (`write_file`, `patch_file`, transactional multi-hunk `search_replace_file`), `.gitignore`/`.agentignore` + Repo-Map, `BlueprintStore`, `AutoVerify`, `main.py --doctor --json`, `main.py --mock-ai`, and **90 automated `pytest` tests** (including a zero-mock live-subprocess `stdio` MCP end-to-end test).

---

## Quick Start (`./run.sh`)

OmniAgent_IDE ships with a **single universal cross-platform launcher (`./run.sh`)** supporting **Linux**, **macOS**, **WSL**, and **Windows (Git Bash / MSYS2 / Cygwin)**. It automatically detects your OS, creates `.venv`, installs `requirements.txt`, optionally starts local Ollama if installed, and launches the IDE while preserving your persistent `cache/` and `loglar/` data.

```bash
git clone https://github.com/ihsan896/OmniAgent_IDE.git
cd OmniAgent_IDE
chmod +x run.sh

# Launch OmniAgent_IDE
./run.sh

# Launch attached directly to any project folder on your machine
./run.sh /path/to/your/project
```

Optional environment variables:
- `OMNIAGENT_PYTHON` — Pin a specific Python 3.10+ interpreter path.
- `OMNIAGENT_DATA_DIR` — Override the isolated IDE data root (`cache/`, `loglar/`).
- `OMNIAGENT_SKIP_OLLAMA=1` — Skip automatic background `ollama serve` startup (for cloud-only setups).

---

## CLI Options & Keyboard Shortcuts

### CLI Options

```bash
./run.sh /path/to/project      # Attach a target Host PC workspace at startup
./run.sh --doctor              # Secret-safe system health report (plain text)
./run.sh --doctor --json       # Secret-safe machine-readable JSON diagnostics
./run.sh --mock-ai             # Deterministic offline mock-AI mode (no API keys needed)
./run.sh --test                # Headless stress & smoke test
./run.sh --reset-onboarding    # Re-run Welcome setup (preserves keys & chats)
./run.sh --factory-reset       # Clean reset (backs up keys.json as chmod 600 keys.json.bak)
```

### Keyboard Shortcuts

| Shortcut / Control | Action |
|---|---|
| `F1` | Open in-app **User Guide** (`❓ Guide` / [README.md](README.md)) |
| `Ctrl+P` | Open **Command Palette** (models, modes, themes, language, MCP, prune ghosts) |
| `Ctrl+Shift+K` | Open **`+ Add Key`** (auto-detect cloud provider & tier) |
| `Ctrl+E` | Open **`🧠 Model Memory & Context`** (`8K`–`1M` presets, prompt preview) |
| `Ctrl+M` | Open **Models & API Manager** (bulk delete, API keys, 2025–2026 catalog) |
| `Ctrl+H` | Open **Hardware-Aware Local Model Recommender** (Ollama MoE + KV-Cache) |
| `Ctrl+K` | Open **Universal MCP Server Manager** (`stdio` & `HTTP-SSE`) |
| `Ctrl+,` | Open **Live Settings Center** (Appearance, AI & Execution, System) |
| `🌐 EN / TR` | Toggle interface language live without restarting |
| `Turbo` / `Full Ask` / `Read-Only` | Switch execution permission mode immediately |
| `Ctrl+W` / `Ctrl+J` / `Ctrl+U` / `Ctrl+B` | Quick Actions: Web Research, Rev-Eng, RapidOCR, GitHub Clone |
| `Enter` / `Shift+Enter` | Send message / insert newline |

---

## Architecture Overview

```mermaid
flowchart TD
    USER["Desktop User (PySide6 IDE)"] --> MW["ui/main_window.py\n3-Tab Workspace: Chat | Activity | Terminal"]
    MW --> SET["ui/settings_dialog.py\nLive 3-Tab Settings + EN/TR"]
    MW --> MCD["ui/model_context_dialog.py\nLive Memory & Context (Ctrl+E)"]
    MW --> AKEY["ui/add_key_dialog.py\n+ Add Key & Free/Paid Tier"]
    MW --> HWUI["ui/hardware_recommender_dialog.py\nHW Recommender (Ctrl+H)"]
    MW --> MCPUI["ui/mcp_manager_dialog.py\nMCP Manager (Ctrl+K)"]
    MW --> AW["AgentWorker / TaskWorker (QThread)"]
    AW --> AG["core/agent.py\nReAct Engine + 3-Mode Gate + CheckpointStore"]
    AG --> PR["core/providers.py\nUnifiedLLMClient (10 Providers + Thinking + 429 Fallback)"]
    AG --> MCP["core/mcp_manager.py & core/mcp_client.py\nLive stdio & HTTP-SSE JSON-RPC 2.0"]
    AG --> TL["tools/__init__.py\n16 Built-In File, Search, Terminal & Rev-Eng Tools"]
    TL -->|Files & Commands| HOST["Target Host PC Workspace"]
    TL -->|State, Keys & Logs| DATA["Isolated Data Root (cache/ & loglar/)"]
```

---

## Repository Layout

```text
OmniAgent_IDE/
├── .github/workflows/ # GitHub Actions CI (py_compile, bash -n, i18n, pytest, doctor, --test)
├── assets/            # App icons (SVG, PNG, ICO)
├── core/              # Agent, 10-provider LLM client, MCP engine, checkpoints, blueprints, repo-map, logger, doctor, i18n
├── modelfiles/        # Unified parametric Ollama Modelfile template (omni_base.Modelfile)
├── tests/             # 90 automated pytest tests (offscreen Qt UI + live-subprocess stdio MCP E2E)
├── tools/             # 16 built-in tools (read/write/patch/search_replace/grep/glob/terminal/web/OCR/rev-eng)
├── ui/                # PySide6 IDE (Chat + Streaming, Activity + Rollback, Terminal, Live Settings, Guide, OOBE)
├── utils/             # Hardened JSON tool-call parser and error definitions
├── run.sh             # Single universal cross-platform launcher (Linux, macOS, WSL, Windows Git Bash)
├── main.py            # CLI entry point (--doctor, --mock-ai, --test, --reset-onboarding, --factory-reset)
├── pyproject.toml     # PEP 621 metadata & pytest configuration
├── requirements.txt   # Core Python dependencies
├── README.md          # Project documentation & quick start
└── LICENSE            # MIT License
```

---

## License

Released under the **MIT License**. See [LICENSE](LICENSE) for full details.
