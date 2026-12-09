# OmniAgent_İDE — Uncensored & Unfiltered Hybrid AI IDE

**OmniAgent_İDE** is an open-source, zero-censorship hybrid **local & cloud desktop AI IDE** built with PySide6 for **unrestricted vibe coding**, cybersecurity research, and reverse engineering.

Designed to operate without artificial guardrails or preachy refusals, OmniAgent_İDE attaches directly to **any project folder on your host PC** to read, patch, run terminal commands, inspect process memory, and connect external MCP servers — while keeping all IDE runtime state (`cache/`, `logs/`, API keys, chats, and settings) strictly isolated from your target codebase.

---

## Screenshots

### Main IDE Workspace
*Isolated host PC project tree, multi-provider selector, `Turbo` / `Full Ask` / `Read-Only` execution modes, live context/RAM bar, and quick shortcuts (`Web`, `Rev-Eng`, `OCR`, `GitHub`).*

![OmniAgent_İDE Main Workspace](assets/screenshots/ide_workspace.png)

### Full-Screen Welcome Setup (OOBE)
| Step 1 — Personalization, Live Themes & Fonts | Step 3 — Cloud, Local (Ollama) or Hybrid Engine |
|---|---|
| ![Welcome Setup Screen](assets/screenshots/oobe_welcome.png) | ![Choose Your AI Engine Screen](assets/screenshots/oobe_ai_engine.png) |

---

## Key Features

- **Zero-Censorship & Unfiltered Vibe Coding Engine:** Built natively for `abliterated` and uncensored local Ollama models, `BLOCK_NONE` safety overrides across all supported filter categories, and an unthrottled technical research directive (`COMMON_RESEARCH_DIRECTIVE`) across all providers.
- **Host PC Workspace Isolation:** Open any project directory on your machine via the workspace panel or CLI (`omniagent /path/to/project`). File tools (`read_file`, `write_file`, `patch_file`, `list_dir`), `execute_terminal`, and agent context bind directly to the target project while IDE caches and logs remain isolated (`~/.local/share/OmniAgent_IDE` on Linux system installs, `%LOCALAPPDATA%\OmniAgent_IDE` on Windows installs, or portable alongside the app).
- **Antigravity-Style 3 Execution Modes (`Turbo` | `Full Ask` | `Read-Only`):**
  - **`Turbo`:** Fully autonomous execution across all enabled tools and MCP servers.
  - **`Full Ask`:** Supervised execution — opens a thread-safe (`QMutex` + `QWaitCondition`) modal preview dialog (`ToolApprovalDialog`) before file writes, patches, terminal commands, memory reads, or mutating MCP tools.
  - **`Read-Only`:** Strict dual-layer protection — strips mutating built-in and MCP tool schemas from the system prompt and hard-blocks them at the execution gate.
- **Unified Parametric Modelfile & 10-Provider `UnifiedLLMClient`:**
  - Supports **Ollama (Local)**, **OpenAI**, **Anthropic (Claude — lightweight native Messages API)**, **Google Gemini (`BLOCK_NONE` + retry + fallback)**, **xAI (Grok)**, **Mistral AI**, **OpenRouter**, **Groq**, **DeepSeek (`reasoning_content`)**, and custom **OpenAI-Compatible** endpoints (LM Studio, vLLM, LocalAI).
  - Single unified `modelfiles/omni_base.Modelfile` preserves each local model's native chat/thinking `TEMPLATE` while avoiding duplicate system-prompt token overhead.
- **Auto-Detecting `+ Add Key` & Persistent `Model Memory` (`Ctrl+Shift+K`):**
  - Paste any API key (plus an optional custom Base URL): OmniAgent_İDE automatically detects the provider from key prefixes (`sk-or-v1-`, `gsk_`, `AIza`, `sk-ant-`, `xai-`, `sk-proj-`, `sk-`) and live `/models` probing, fetches current models, and lets you configure per-model **Context Window (`num_ctx`)** and persistent **Model Memory** (`[PERSISTENT MODEL MEMORY]`) remembered across chats.
- **Full-Screen Welcome Setup (OOBE) & Factory Reset:**
  - Windows 11-inspired 3-step full-screen onboarding (`English` default with instant `Türkçe` toggle):
    1. **Welcome** — Name, language, 4 live theme cards (`Dark Obsidian`, `Midnight Cyber`, `Nord Slate`, `Light Clean`), and UI/Code fonts.
    2. **System information read...** — Live background RAM, CPU (`AVX2`/`NEON`), GPU, and VRAM scan with automatic `num_ctx`, `num_gpu`, and `num_thread` optimization.
    3. **Choose Your AI Engine** — Pick **Cloud Models**, **Local Models (Ollama)**, or **Both (Hybrid)** (with *Skip for now*).
  - Built-in soft reset (`--reset-onboarding`, preserves keys & chats) and full factory reset (`--factory-reset`, optional `chmod 600` `keys.json.bak` backup).
- **Hardware-Aware Local Model Recommender & 2025–2026 Catalog (`Ctrl+H`, `Ctrl+M`):**
  - Scans RAM, CPU SIMD flags, and NVIDIA/AMD/Intel/Apple/WMI GPUs; scores local models using **MoE total parameter weights** + target `num_ctx` **KV-Cache** memory (`Optimal (GPU)`, `Compatible (Hybrid/CPU)`, `Borderline`, `Insufficient`).
  - One-click `ollama pull` + unified Modelfile build + activation, plus automatic fallback to local Ollama when no cloud API keys are configured.
- **Universal MCP Client Engine (`stdio` & `HTTP-SSE`, `Ctrl+K`):**
  - JSON-RPC 2.0 (`initialize`, `notifications/initialized`, `tools/list`, `tools/call`) with 64 KB+ full-frame reading, `cancel_event` cancellation, per-tool permissions (`auto` / `read_only` / `mutating` / `disabled`), `num_ctx`-aware prompt budgeting, and clean subprocess shutdown.
  - One-click cybersecurity & reverse-engineering templates: **Ghidra MCP**, **Frida MCP**, **Radare2 MCP**, **HexStrike AI**, and **WireMCP**.
- **Command Palette (`Ctrl+P`) & Live Context / Speed Bar:**
  - Instant keyboard palette to switch models, execution modes, themes, workspaces, MCP servers, or re-run Welcome setup.
  - Real-time estimated context fill progress bar (`~X.XK / YK ctx`) and response speed (`s` / `tok/s`).

---

## Architecture Overview

```mermaid
flowchart TD
    USER["Desktop User (PySide6 IDE)"] --> MW["ui/main_window.py (MainWindow)"]
    MW --> OOBE["ui/oobe_wizard.py\n3-Step Full-Screen Welcome & HW Scan"]
    MW --> CPAL["ui/command_palette.py\nCommand Palette (Ctrl+P)"]
    MW --> AKEY["ui/add_key_dialog.py\nAuto-Detect + Add Key (Ctrl+Shift+K)"]
    MW --> HWUI["ui/hardware_recommender_dialog.py\nHardware Model Recommender (Ctrl+H)"]
    MW --> MCPUI["ui/mcp_manager_dialog.py\nUniversal MCP Manager (Ctrl+K)"]
    MW --> AW["AgentWorker / TaskWorker (QThread)"]
    AW --> AG["core/agent.py\nReAct Engine + 3-Mode Security Gate"]
    AG --> PR["core/providers.py\nUnifiedLLMClient (10 Providers)"]
    AG --> MCP["core/mcp_manager.py & core/mcp_client.py\nstdio & HTTP-SSE JSON-RPC 2.0"]
    AG --> TL["tools/__init__.py\n13 Built-In System & Rev-Eng Tools"]
    TL -->|Files & Terminal| HOST["Target Host PC Workspace"]
    TL -->|State, Keys & Logs| DATA["Isolated User Data Root (cache/ & logs/)"]
```

---

## Installation

### Linux (Standalone `.deb` Package)

A ready-to-install Debian/Ubuntu/Parrot OS package can be built or installed directly from `linux/`:

```bash
# Build the standalone .deb package (outputs linux/omniagent-ide_2.0.0_amd64.deb)
./linux/build_deb.sh

# Install via apt/dpkg (or double-click the .deb in your file manager)
sudo apt install ./linux/omniagent-ide_2.0.0_amd64.deb
```

Installing the `.deb` deploys the application into `/opt/omniagent-ide`, sets up `/usr/bin/omniagent`, registers the **Application Menu** entry, creates an executable **Desktop shortcut** (`OmniAgent_IDE.desktop`), and keeps user data isolated in `~/.local/share/OmniAgent_IDE`. Once installed, you can safely delete the extracted archive folder.

To run directly from source on Linux (with automatic rootless Ollama setup if missing):

```bash
./linux/OmniAgent_IDE.sh
```

### Windows (Standalone `.exe` & One-Click `Setup.exe`)

Build a standalone `OmniAgent_IDE.exe` (embedded icon + UAC admin) and — when [Inno Setup 6](https://jrsoftware.org/isinfo.php) is installed — a one-click **`windows\OmniAgent_IDE_Setup.exe`** installer:

```powershell
# PowerShell (or double-click windows\build_windows.cmd)
powershell -ExecutionPolicy Bypass -File windows\build_windows.ps1
```

- **`windows\OmniAgent_IDE_Setup.exe`:** Installs into `C:\Program Files\OmniAgent_IDE`, creates **Desktop** and **Start Menu** shortcuts, adds `omniagent` to system `PATH`, includes an optional silent Ollama installation task, and provides a clean uninstaller. User data is automatically stored in `%LOCALAPPDATA%\OmniAgent_IDE`.
- **`windows\dist\OmniAgent_IDE\OmniAgent_IDE.exe`:** Portable standalone executable with no `.bat` files exposed to end users.

---

## CLI Usage & Keyboard Shortcuts

### CLI Options

```bash
# Launch attached to the current directory (after .deb / Setup.exe install)
omniagent

# Launch attached to a specific project folder
omniagent /path/to/target-project

# Re-run the full-screen Welcome setup (preserves API keys and chats)
omniagent --reset-onboarding

# Full factory reset (backs up cache/keys.json as keys.json.bak with chmod 600)
omniagent --factory-reset

# Headless smoke & stress test (does not open GUI or OOBE)
python3 main.py --test
```

### Keyboard Shortcuts

| Shortcut / Control | Action |
|---|---|
| `Ctrl+P` | Open the **Command Palette** (models, modes, themes, MCP, workspace, OOBE) |
| `Ctrl+Shift+K` | Open **`+ Add Key`** (auto-detect provider, fetch models, set `num_ctx` & `Model Memory`) |
| `Ctrl+M` | Open **Models & API Manager** (active models, API keys, 2025–2026 catalog) |
| `Ctrl+H` | Open **Hardware-Aware Local Model Recommender** |
| `Ctrl+K` | Open **Universal MCP Server Manager** (`stdio` & `HTTP-SSE`) |
| `Ctrl+,` | Open **Personalization & Settings** (name, language, themes, fonts, Factory Reset) |
| `Turbo` / `Full Ask` / `Read-Only` | Switch execution mode immediately |
| `Ctrl+W` / `Ctrl+J` / `Ctrl+U` / `Ctrl+B` | Quick triggers for Web Research, Reverse Engineering, RapidOCR, and GitHub Clone |
| `Enter` / `Shift+Enter` | Send message / insert newline |

---

## Repository Layout

```text
OmniAgent_İDE/
├── assets/         # Official vector & raster icons (SVG, PNG, ICO) and README screenshots
├── core/           # Agent engine, 10 providers, MCP client/manager, catalog, hardware, key detector, factory reset
├── linux/          # Smart Linux launcher (OmniAgent_IDE.sh) & standalone .deb builder (build_deb.sh)
├── modelfiles/     # Unified parametric Ollama Modelfile template (omni_base.Modelfile)
├── tools/          # 13 built-in workspace, terminal, web, OCR & reverse-engineering tools
├── ui/             # PySide6 desktop IDE, full-screen OOBE, Command Palette & live themes
├── utils/          # Nested JSON tool-call parser and error definitions
├── windows/        # PyInstaller spec, Inno Setup 6 installer script & Windows build pipeline
├── main.py         # Application entry point & CLI flags
├── LICENSE         # MIT License
└── README.md       # Project documentation
```

---

## License

Released under the **MIT License**. See [LICENSE](LICENSE) for full details.
