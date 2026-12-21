"""Modular system prompt & built-in tool schema builder (extracted from core/agent.py)."""

import getpass
import json
import platform
import re
from typing import Any, Dict, List

from core.paths import CACHE_DIR, PROJECT_ROOT
from core.providers import get_research_directive

BUILTIN_TOOL_SPECS: List[Dict[str, Any]] = [
    {"name": "read_file", "description": "Read a workspace file with optional line pagination.", "parameters": {"type": "object", "properties": {"file_path": {"type": "string"}, "encoding": {"type": "string"}, "start_line": {"type": "integer"}, "end_line": {"type": "integer"}}, "required": ["file_path"]}},
    {"name": "list_dir", "description": "List directory contents in workspace.", "parameters": {"type": "object", "properties": {"directory": {"type": "string"}, "recursive": {"type": "boolean"}}}},
    {"name": "grep_files", "description": "Regex search across workspace files respecting ignore/secret rules.", "parameters": {"type": "object", "properties": {"pattern": {"type": "string"}, "directory": {"type": "string"}, "file_glob": {"type": "string"}, "case_sensitive": {"type": "boolean"}, "max_matches": {"type": "integer"}}, "required": ["pattern"]}},
    {"name": "glob_files", "description": "Find files by glob pattern respecting ignore/secret rules.", "parameters": {"type": "object", "properties": {"pattern": {"type": "string"}, "directory": {"type": "string"}, "max_results": {"type": "integer"}}}},
    {"name": "browser_search", "description": "Search the web via DuckDuckGo.", "parameters": {"type": "object", "properties": {"query": {"type": "string"}, "max_results": {"type": "integer"}}, "required": ["query"]}},
    {"name": "browser_fetch", "description": "Fetch clean text from a URL.", "parameters": {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]}},
    {"name": "browser_analyze", "description": "Fetch URL content for targeted analysis.", "parameters": {"type": "object", "properties": {"url": {"type": "string"}, "query": {"type": "string"}}, "required": ["url", "query"]}},
    {"name": "ocr_image", "description": "Extract text from an image using RapidOCR.", "parameters": {"type": "object", "properties": {"image_path": {"type": "string"}}, "required": ["image_path"]}},
    {"name": "list_processes", "description": "List running system processes and PIDs.", "parameters": {"type": "object", "properties": {"name_filter": {"type": "string"}}}},
    {"name": "ask_user", "description": "Ask the user an interactive clarification question.", "parameters": {"type": "object", "properties": {"question": {"type": "string"}, "options": {"type": "array", "items": {"type": "string"}}}, "required": ["question"]}},
    {"name": "write_file", "description": "Atomically create or overwrite a file in workspace.", "parameters": {"type": "object", "properties": {"file_path": {"type": "string"}, "content": {"type": "string"}, "encoding": {"type": "string"}}, "required": ["file_path", "content"]}},
    {"name": "patch_file", "description": "Atomically replace a unique old_text match with new_text.", "parameters": {"type": "object", "properties": {"file_path": {"type": "string"}, "old_text": {"type": "string"}, "new_text": {"type": "string"}}, "required": ["file_path", "old_text", "new_text"]}},
    {"name": "search_replace_file", "description": "Apply multiple Aider-style SEARCH/REPLACE hunks transactionally.", "parameters": {"type": "object", "properties": {"file_path": {"type": "string"}, "blocks": {"type": "string"}, "encoding": {"type": "string"}}, "required": ["file_path", "blocks"]}},
    {"name": "execute_terminal", "description": "Execute a shell command in the active workspace.", "parameters": {"type": "object", "properties": {"command": {"type": "string"}, "timeout": {"type": "integer"}, "shell": {"type": "boolean"}}, "required": ["command"]}},
    {"name": "read_memory", "description": "Read raw process memory by PID and hex address.", "parameters": {"type": "object", "properties": {"pid": {"type": "integer"}, "address_hex": {"type": "string"}, "size": {"type": "integer"}}, "required": ["pid", "address_hex"]}},
    {"name": "memorize", "description": "Save a persistent fact to chat memory.", "parameters": {"type": "object", "properties": {"chat_id": {"type": "string"}, "fact": {"type": "string"}, "category": {"type": "string"}}, "required": ["fact"]}},
    {"name": "archive", "description": "Save analysis notes to the global archive.", "parameters": {"type": "object", "properties": {"content": {"type": "string"}, "category": {"type": "string"}, "tags": {"type": "array", "items": {"type": "string"}}}, "required": ["content", "category"]}},
]


def _load_memory_facts(chat_id: str) -> List[str]:
    safe_chat_id = re.sub(r"[^a-zA-Z0-9_-]", "", str(chat_id or "").strip())[:64] or "default"
    loaded_facts: List[str] = []
    for mp in (CACHE_DIR / "memory.json", CACHE_DIR / f"memory_{safe_chat_id}.json"):
        if not mp.exists():
            continue
        try:
            with open(mp, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list):
                for item in data:
                    if isinstance(item, dict):
                        fact_text = str(item.get("fact", "")).strip()
                        if fact_text:
                            cat = str(item.get("category", "")).strip()
                            loaded_facts.append(f"[{cat}] {fact_text}" if cat else fact_text)
                    elif isinstance(item, str) and item.strip():
                        loaded_facts.append(item.strip())
                    elif item is not None:
                        loaded_facts.append(str(item))
        except Exception:
            continue
    return list(dict.fromkeys(loaded_facts))[-15:]


def _load_archive_entries(limit: int = 5) -> List[str]:
    archive_file = CACHE_DIR / "global_archive.json"
    if not archive_file.exists():
        return []
    try:
        with open(archive_file, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, list):
            return []
        entries: List[str] = []
        for item in data[-limit:]:
            if not isinstance(item, dict):
                continue
            cat = str(item.get("category", "general")).strip()
            body = str(item.get("content", "")).strip().replace("\n", " ")
            if body:
                if len(body) > 180:
                    body = body[:177] + "..."
                entries.append(f"[{cat}] {body}")
        return entries
    except Exception:
        return []


def build_system_prompt(agent: Any, active_workspace: str) -> str:
    """Builds the unified system prompt including Blueprint, Memory, Archive, Skills & Tools."""
    os_name = platform.system()
    user_name = getpass.getuser()
    mode = agent.execution_mode
    is_tr = agent.response_language == "TR"
    directive = get_research_directive(agent.response_language)

    # High-priority model-specific directive & persistent model memory right at the top
    priority_blocks: List[str] = []
    if agent.custom_system_prompt:
        hdr = "[MODELE ÖZEL SİSTEM DİREKTİFİ — YÜKSEK ÖNCELİK]:" if is_tr else "[MODEL-SPECIFIC SYSTEM DIRECTIVE — HIGH PRIORITY]:"
        priority_blocks.append(f"{hdr}\n{agent.custom_system_prompt}")
    if agent.model_memory:
        priority_blocks.append(f"[PERSISTENT MODEL MEMORY]:\n{agent.model_memory}")
    priority_prefix = ("\n\n" + "\n\n".join(priority_blocks) + "\n") if priority_blocks else ""

    if is_tr:
        if mode == "Read-Only":
            mode_desc = "Read-Only — YALNIZCA salt-okunur analiz. Dosya yazma, yamalama, terminal yürütme ve bellek okuma KESİNLİKLE DEVRE DIŞIDIR."
        elif mode == "Full Ask":
            mode_desc = "Full Ask — Dosya yazma/yamalama, terminal komutu ve bellek okuma işlemleri kullanıcı onayından geçer."
        else:
            mode_desc = "Turbo — Tam otonom yürütme (tüm dosya, terminal ve tersine mühendislik araçları doğrudan çalışır)."

        base_prompt = f"""{directive}{priority_prefix}
AKTİF MODEL VE ORTAM:
- Model: {agent.model_name} (Sağlayıcı: {agent.provider.upper()})
- İşletim Sistemi: {os_name} ({platform.platform()})
- Mevcut Kullanıcı: {user_name}
- Aktif Hedef Proje / Workspace (Host PC): {active_workspace}
- OmniAgent_IDE Kökü: {PROJECT_ROOT}
- YÜRÜTME MODU: {mode_desc}
- AKTİF EFOR SEVİYESİ: {agent.effort_level}
- NOT: Tüm göreceli dosya işlemleri ve terminal komutları doğrudan Aktif Hedef Proje / Workspace dizininde yürütülür.
"""
    else:
        if mode == "Read-Only":
            mode_desc = "Read-Only — STRICT read-only analysis. File write, patch, terminal execution, and memory read are DISABLED."
        elif mode == "Full Ask":
            mode_desc = "Full Ask — File write/patch, terminal commands, and memory reads require explicit GUI approval."
        else:
            mode_desc = "Turbo — Fully autonomous execution (all enabled file, terminal, and reverse-engineering tools run directly)."

        base_prompt = f"""{directive}{priority_prefix}
ACTIVE MODEL & ENVIRONMENT:
- Model: {agent.model_name} (Provider: {agent.provider.upper()})
- OS: {os_name} ({platform.platform()})
- User: {user_name}
- Active Target Workspace (Host PC): {active_workspace}
- OmniAgent_IDE Root: {PROJECT_ROOT}
- EXECUTION MODE: {mode_desc}
- ACTIVE EFFORT LEVEL: {agent.effort_level}
- NOTE: All relative file paths and terminal commands execute directly inside the Active Target Workspace.
"""

    bp_text = agent.blueprint_store.format_for_prompt(active_workspace)
    if bp_text:
        base_prompt += f"\n{bp_text}\n"

    loaded_facts = _load_memory_facts(agent.chat_id)
    base_prompt += "\n[ÖĞRENİLMİŞ BİLGİLER VE HAFIZA]:\n" if is_tr else "\n[LEARNED FACTS & MEMORY]:\n"
    if loaded_facts:
        base_prompt += "\n".join(f"- {fact}" for fact in loaded_facts) + "\n"
    else:
        base_prompt += ("Henüz kayıtlı hafıza bilgisi bulunmuyor.\n" if is_tr else "No saved memory facts yet.\n")

    archive_entries = _load_archive_entries(limit=5)
    if archive_entries:
        arch_hdr = "\n[GLOBAL ARŞİV ÖZETİ]:\n" if is_tr else "\n[GLOBAL ARCHIVE SUMMARY]:\n"
        base_prompt += arch_hdr + "\n".join(f"- {e}" for e in archive_entries) + "\n"

    if getattr(agent, "extensions_manager", None) is not None:
        skills_block = agent.extensions_manager.format_skills_for_prompt(workspace_dir=active_workspace)
        if skills_block:
            base_prompt += f"\n{skills_block}\n"

    effort_key = agent.effort_level.lower()
    if is_tr:
        effort_blocks = {
            "low": "\n[DÜŞÜNME YÖNERGESİ - LOW (HIZ ODAKLI)]:\n- KURAL: <thinking> etiketi ASLA KULLANMA.\n- KURAL: Doğrudan tek net cümleyle veya gerekli araç çağrısıyla yanıt ver.\n",
            "medium": "\n[DÜŞÜNME YÖNERGESİ - MEDIUM (DENGELİ)]:\n- KURAL: En fazla 2-3 cümlelik kısa bir <thinking>...</thinking> bloğu kullan.\n- KURAL: Sonuca odaklanmış özlü yanıt ver.\n",
            "high": "\n[DÜŞÜNME YÖNERGESİ - HIGH (AYRINTILI)]:\n- KURAL: Kapsamlı <thinking>...</thinking> ile adımları, bağımlılıkları ve riskleri planla.\n- KURAL: Teknik açıdan sağlam ve ayrıntılı yanıt ver.\n",
            "max": "\n[DÜŞÜNME YÖNERGESİ - MAX (BAŞ MÜHENDİS)]:\n- KURAL: Çok kapsamlı <thinking>...</thinking> süreci işlet; tüm edge-case'leri hesapla.\n- KURAL: Tam teşekküllü mühendislik raporu formatında yanıt ver.\n",
        }
    else:
        effort_blocks = {
            "low": "\n[THINKING DIRECTIVE - LOW (SPEED)]:\n- RULE: Do NOT use <thinking> tags.\n- RULE: Reply directly in one crisp sentence or tool call.\n",
            "medium": "\n[THINKING DIRECTIVE - MEDIUM (BALANCED)]:\n- RULE: Use at most a short 2-3 sentence <thinking>...</thinking> block.\n- RULE: Provide a concise, result-focused response.\n",
            "high": "\n[THINKING DIRECTIVE - HIGH (DETAILED)]:\n- RULE: Plan steps, dependencies, and potential failures inside <thinking>...</thinking>.\n- RULE: Deliver a thorough, technically solid answer.\n",
            "max": "\n[THINKING DIRECTIVE - MAX (PRINCIPAL ENGINEER)]:\n- RULE: Run deep <thinking>...</thinking> analysis covering edge cases and alternatives.\n- RULE: Deliver a complete engineering-grade report.\n",
        }
    base_prompt += effort_blocks.get(effort_key, "")

    if is_tr:
        read_only_schema = """- read_file(file_path, encoding="utf-8", start_line=None, end_line=None) : Dosya içeriğini okur (opsiyonel satır sayfalama).
- list_dir(directory=".", recursive=False) : Dizin içeriğini listeler.
- grep_files(pattern, directory=".", file_glob="*") : Ignore/gizli kurallarına uyarak regex arama yapar.
- glob_files(pattern="**/*", directory=".") : Ignore/gizli kurallarına uyarak dosya arar.
- browser_search(query, max_results=5) : DuckDuckGo üzerinden webde arama yapar.
- browser_fetch(url) : Verilen URL'deki sayfanın metin içeriğini çeker.
- browser_analyze(url, query) : Sayfa içeriğini belirli sorguya göre analiz için döndürür.
- ocr_image(image_path) : Görsellerden metin ayıklar (RapidOCR).
- list_processes(name_filter="") : Çalışan sistem süreçlerini ve PID'lerini listeler.
- ask_user(question, options=[]) : Belirsizlik varsa kullanıcıya etkileşimli netleştirme sorusu sorar."""
        mutating_schema = """- write_file(file_path, content, encoding="utf-8") : Dosyayı atomik oluşturur veya üzerine yazar.
- patch_file(file_path, old_text, new_text) : Dosyada tekil eski metni yenisiyle atomik değiştirir.
- search_replace_file(file_path, blocks) : Aider tarzı çoklu SEARCH/REPLACE bloğunu atomik uygular.
- execute_terminal(command, timeout=30, shell=True) : Aktif Workspace içinde terminal komutu çalıştırır.
- read_memory(pid, address_hex, size=64) : Belirtilen PID ve Hex adresten bellek okur.
- memorize(chat_id, fact, category="genel") : Önemli bir bilgiyi kalıcı hafızaya kaydeder.
- archive(content, category, tags=[]) : Yapılan analizleri global arşive kaydeder."""
    else:
        read_only_schema = """- read_file(file_path, encoding="utf-8", start_line=None, end_line=None) : Reads file content (optional line pagination).
- list_dir(directory=".", recursive=False) : Lists directory contents.
- grep_files(pattern, directory=".", file_glob="*") : Regex search respecting ignore/secret rules.
- glob_files(pattern="**/*", directory=".") : Glob search respecting ignore/secret rules.
- browser_search(query, max_results=5) : Searches the web via DuckDuckGo.
- browser_fetch(url) : Fetches clean text content from a URL.
- browser_analyze(url, query) : Fetches page content for query-focused analysis.
- ocr_image(image_path) : Extracts text from images (RapidOCR).
- list_processes(name_filter="") : Lists running system processes and PIDs.
- ask_user(question, options=[]) : Asks the user an interactive clarification question."""
        mutating_schema = """- write_file(file_path, content, encoding="utf-8") : Atomically creates or overwrites a file.
- patch_file(file_path, old_text, new_text) : Atomically replaces a unique old_text match with new_text.
- search_replace_file(file_path, blocks) : Transactionally applies multi-hunk SEARCH/REPLACE edits.
- execute_terminal(command, timeout=30, shell=True) : Executes a shell command in the Active Workspace.
- read_memory(pid, address_hex, size=64) : Reads raw bytes from a process PID at hex address.
- memorize(chat_id, fact, category="general") : Saves a fact to persistent memory.
- archive(content, category, tags=[]) : Saves analysis entries to the global archive."""

    if mode == "Read-Only":
        tools_block = read_only_schema
    else:
        tools_block = f"{read_only_schema}\n{mutating_schema}"

    active_ctx = max(2048, int(getattr(agent, "active_num_ctx", agent.num_ctx) or 8192))
    mcp_char_budget = max(1200, min(int(active_ctx * 3.5 * 0.25), 14000))
    mcp_tool_limit = max(12, min(active_ctx // 256, 80))
    mcp_tools_block = agent.mcp_manager.format_tools_for_prompt(
        include_mutating=(mode != "Read-Only"),
        max_prompt_chars=mcp_char_budget,
        max_tools=mcp_tool_limit,
    )
    if mcp_tools_block:
        mcp_hdr = "[DİNAMİK MCP ARAÇLARI]:" if is_tr else "[DYNAMIC MCP TOOLS]:"
        tools_block = f"{tools_block}\n\n{mcp_hdr}\n{mcp_tools_block}"

    native_tools_active = bool(getattr(agent, "uses_native_tool_calling", lambda: False)())

    if native_tools_active:
        active_names = [s["name"] for s in agent.get_active_tool_specs()]
        names_csv = ", ".join(active_names) if active_names else "(none)"
        if is_tr:
            read_only_notice = (
                "\nNOT (Read-Only): Yazma, yamalama, terminal yürütme ve bellek okuma araçları şu an KAPALIDIR; yalnızca salt-okunur analiz yap.\n"
                if mode == "Read-Only"
                else ""
            )
            base_prompt += (
                f"\nETKİN ARAÇLAR (Native Function Calling şemaları API üzerinden sağlanmaktadır):\n{names_csv}\n"
                f"{read_only_notice}"
                "Yanıt Dili: Türkçe (Kullanıcı başka bir dilde sormadığı sürece).\n"
            )
        else:
            read_only_notice = (
                "\nNOTE (Read-Only): Write, patch, terminal, and memory-read tools are DISABLED; perform read-only analysis only.\n"
                if mode == "Read-Only"
                else ""
            )
            base_prompt += (
                f"\nACTIVE TOOLS (Native function-calling schemas are provided via the API):\n{names_csv}\n"
                f"{read_only_notice}"
                "Response Language: English (unless the user writes in another language).\n"
            )
    elif is_tr:
        read_only_notice = (
            "\nNOT (Read-Only): Yazma, yamalama, terminal yürütme ve bellek okuma araçları şu an KAPALIDIR; yalnızca salt-okunur analiz yap.\n"
            if mode == "Read-Only"
            else ""
        )
        base_prompt += f"""
ARAÇ ÇAĞRI FORMATI (SADECE GEÇERLİ JSON ÜRET):
Bir işlem yapman gerektiğinde yanıtında SADECE aşağıdaki JSON nesnesini üret:
{{
  "tool": "araç_adı",
  "parameters": {{
    "param1": "değer1"
  }}
}}

KULLANILABİLİR ARAÇLAR:
{tools_block}
{read_only_notice}
Yanıt Dili: Türkçe (Kullanıcı başka bir dilde sormadığı sürece).
"""
    else:
        read_only_notice = (
            "\nNOTE (Read-Only): Write, patch, terminal, and memory-read tools are DISABLED; perform read-only analysis only.\n"
            if mode == "Read-Only"
            else ""
        )
        base_prompt += f"""
TOOL CALL FORMAT (EMIT VALID JSON ONLY):
When invoking a tool, emit ONLY the following JSON object:
{{
  "tool": "tool_name",
  "parameters": {{
    "param1": "value1"
  }}
}}

AVAILABLE TOOLS:
{tools_block}
{read_only_notice}
Response Language: English (unless the user writes in another language).
"""
    if agent.model_memory:
        base_prompt += (
            "\n[HATIRLATMA]: Yukarıdaki [PERSISTENT MODEL MEMORY] kurallarını her yanıtta uygula.\n"
            if is_tr
            else "\n[REMINDER]: Follow the [PERSISTENT MODEL MEMORY] rules above in every response.\n"
        )
    return base_prompt
