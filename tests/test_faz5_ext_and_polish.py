"""Offline Faz 5 tests: ExtensionsManager, single version source, archive memory, Windows VRAM, catalog audit & Light Clean."""

import hashlib
import json
import tomllib
import zipfile
from pathlib import Path
from unittest.mock import patch

from core.agent import AGENT_VERSION, OmniAgent
from core.catalog import OFFLINE_SEED_CATALOG
from core.checkpoint_store import CheckpointStore
from core.doctor import collect_doctor_report
from core.extensions_manager import ExtensionsManager
from core.hardware import _parse_windows_gpu_probe
from core.mcp_client import MCP_CLIENT_INFO
from core.model_registry import ModelRegistry
from core.version import __version__
from ui.effort_slider import EffortSlider
from ui.theme_manager import apply_settings_to_app, get_theme
from ui.tool_approval_dialog import ToolApprovalDialog


def test_extensions_manager_skills_addons_and_namespace(tmp_path):
    skills_dir = tmp_path / "skills"
    addons_dir = tmp_path / "addons"
    ws = tmp_path / "ws"
    (skills_dir / "global_sk").mkdir(parents=True)
    (skills_dir / "global_sk" / "SKILL.md").write_text(
        "---\nname: Global Audit\ndescription: Global audit checklist\n---\nCheck logs first.",
        encoding="utf-8",
    )
    (ws / ".omniagent" / "skills" / "local_sk").mkdir(parents=True)
    (ws / ".omniagent" / "skills" / "local_sk" / "SKILL.md").write_text(
        "---\nname: Local RevEng\ndescription: Binary checklist\n---\nInspect ELF headers.",
        encoding="utf-8",
    )
    # Symlink skill must be skipped
    outside_sk = tmp_path / "ext_sk"
    outside_sk.mkdir()
    (outside_sk / "SKILL.md").write_text("SHOULD_NOT_LOAD", encoding="utf-8")
    (skills_dir / "link_sk").symlink_to(outside_sk)

    mgr = ExtensionsManager(skills_dir=skills_dir, addons_dir=addons_dir)
    skills = mgr.load_skills(workspace_dir=ws)
    names = {s["name"] for s in skills}
    assert "Global Audit" in names and "Local RevEng" in names
    assert all("SHOULD_NOT_LOAD" not in s["body"] for s in skills)
    prompt_txt = mgr.format_skills_for_prompt(workspace_dir=ws)
    assert "Global Audit" in prompt_txt and "Local RevEng" in prompt_txt

    # Reject zip-slip archive
    bad_zip = tmp_path / "evil.zip"
    with zipfile.ZipFile(bad_zip, "w") as zf:
        zf.writestr("../evil.txt", "pwn")
        zf.writestr("addon.json", json.dumps({"id": "evil", "name": "Evil"}))
    res_bad = mgr.install_addon_archive(bad_zip)
    assert res_bad["success"] is False and res_bad["reason"] == "zip_slip"

    # Valid add-on zip + SHA-256 verification
    good_zip = tmp_path / "good.zip"
    with zipfile.ZipFile(good_zip, "w") as zf:
        zf.writestr(
            "addon.json",
            json.dumps({
                "id": "demo_addon",
                "name": "Demo Addon",
                "tools": [{"name": "ping_tool", "description": "Ping check"}],
            }),
        )
    good_sha = hashlib.sha256(good_zip.read_bytes()).hexdigest()

    res_mismatch = mgr.install_addon_archive(good_zip, expected_sha256="0" * 64)
    assert res_mismatch["success"] is False and res_mismatch["reason"] == "sha256_mismatch"

    res_ok = mgr.install_addon_archive(good_zip, expected_sha256=good_sha)
    assert res_ok["success"] is True

    ns = mgr.build_unified_tool_namespace(
        [{"name": "read_file", "description": "Read"}],
        workspace_dir=ws,
    )
    assert "builtin:read_file" in ns
    assert "addon__demo_addon__ping_tool" in ns
    assert "skill:global_audit" in ns
    assert "skill:local_reveng" in ns


def test_single_version_source():
    pyproject = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))
    assert pyproject["project"]["version"] == __version__
    assert MCP_CLIENT_INFO["version"] == __version__
    assert AGENT_VERSION == __version__
    with patch.object(ModelRegistry, "list_installed_ollama_tags", return_value=(None, "offline")):
        report = collect_doctor_report()
    assert report["version"] == __version__


def test_global_archive_is_read_into_system_prompt(isolated_data_dir, tmp_path):
    cache_dir = isolated_data_dir / "cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    archive_file = cache_dir / "global_archive.json"
    archive_file.write_text(
        json.dumps([{"category": "reveng", "content": "ARCHIVE_CANARY_FACT_42", "tags": ["elf"]}]),
        encoding="utf-8",
    )

    with patch("core.prompt_builder.CACHE_DIR", cache_dir):
        agent = OmniAgent(mock_ai=True)
        agent.checkpoint_store = CheckpointStore(isolated_data_dir / "checkpoints")
        agent.set_workspace(tmp_path)
        prompt = agent._build_system_prompt()
    assert "ARCHIVE_CANARY_FACT_42" in prompt


def test_windows_64bit_vram_parsing_no_4gb_clamp():
    payload = json.dumps([
        {"Name": "AMD Radeon RX 7900 XTX", "qwMemorySize": 24 * (1024 ** 3)},
        {"Name": "NVIDIA RTX 4070", "qwMemorySize": str(12 * (1024 ** 3))},
    ])
    gpus = _parse_windows_gpu_probe(payload, ram_total_gb=32.0)
    assert len(gpus) == 2
    assert gpus[0].vram_gb == 24.0
    assert gpus[1].vram_gb == 12.0


def test_catalog_seed_tags_verified_and_clean():
    deprecated_fictional = {
        "lfm3:1.7b",
        "granite4.2:3b",
        "bonsai-2:4b",
        "gemma4:e2b",
        "granite4.2:8b",
        "mimo-v2.6:9b",
        "inkling-2-mini:26b",
        "qwen3.8:27b",
        "nemotron-3.5-lightning:30b",
        "flint-1.1:40b",
    }
    for entry in OFFLINE_SEED_CATALOG:
        assert entry["model_id"] not in deprecated_fictional
        if entry.get("is_local"):
            assert entry.get("verified_tag") is True


def test_light_clean_theme_removes_hardcoded_dark_qss(qapp):
    light = get_theme("light_clean")
    apply_settings_to_app(qapp, {"theme": "light_clean", "language": "EN"})

    es = EffortSlider()
    es.apply_personalization({"theme": "light_clean", "language": "EN"}, light)
    turbo_qss = es._mode_buttons["Turbo"].styleSheet()
    assert light["bg_button"] in turbo_qss
    assert "#262626" not in turbo_qss
    assert "#1E1E1E" not in es.styleSheet()

    dlg = ToolApprovalDialog("execute_terminal", {"command": "echo hi"})
    try:
        dlg_qss = dlg.styleSheet()
        assert light["bg_main"] in dlg_qss
        assert "#1E1E1E" not in dlg_qss
        assert "#141414" not in dlg_qss
    finally:
        dlg.close()
        apply_settings_to_app(qapp, {"theme": "dark_obsidian", "language": "EN"})
