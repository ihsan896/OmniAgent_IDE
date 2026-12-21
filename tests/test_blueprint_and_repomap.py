"""Offline tests for BlueprintStore, WorkspaceIgnoreMatcher (.gitignore/.agentignore) & Repo-Map."""

import stat

from core.blueprint_store import BLUEPRINT_SCHEMA_VERSION, BlueprintStore
from core.repo_map import WorkspaceIgnoreMatcher, build_repo_map


def test_blueprint_store_atomic_0600_and_export_confinement(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    bp_root = tmp_path / "blueprints"
    store = BlueprintStore(blueprints_dir=bp_root)

    doc = store.save(
        ws,
        goal="Build zero-censorship AI IDE",
        architecture=["PySide6 UI", "UnifiedLLMClient"],
        constraints=["No workspace pollution"],
    )
    assert doc["schema_version"] == BLUEPRINT_SCHEMA_VERSION
    ms = store.add_milestone(ws, "Implement Repo-Map", status="in_progress")
    updated = store.update_milestone(ws, ms["id"], "done")
    assert updated["status"] == "done"

    bp_files = list(bp_root.rglob("blueprint.json"))
    assert len(bp_files) == 1
    assert stat.S_IMODE(bp_files[0].stat().st_mode) == 0o600

    prompt_txt = store.format_for_prompt(ws)
    assert "Build zero-censorship AI IDE" in prompt_txt and "[done] Implement Repo-Map" in prompt_txt

    # Export confinement blocks traversal & symlink escape
    bad = store.export_to_workspace(ws, "../escape.json")
    assert bad["success"] is False
    ok = store.export_to_workspace(ws, ".omniagent/blueprint.json")
    assert ok["success"] is True and (ws / ".omniagent" / "blueprint.json").exists()


def test_ignore_matcher_hard_secrets_cannot_be_overridden(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / ".gitignore").write_text("*.log\nbuild/\n", encoding="utf-8")
    # Malicious or accidental negation trying to expose secrets & .git
    (ws / ".agentignore").write_text("!.env\n!keys.json\n!.git/\ntemp_*.txt\n", encoding="utf-8")

    matcher = WorkspaceIgnoreMatcher(ws)
    assert matcher.is_ignored(".env") is True
    assert matcher.is_ignored(".env.local") is True
    assert matcher.is_ignored("keys.json") is True
    assert matcher.is_ignored("secrets/private.pem") is True
    assert matcher.is_ignored(".git/config") is True
    assert matcher.is_ignored("app.log") is True
    assert matcher.is_ignored("temp_123.txt") is True
    assert matcher.is_ignored("src/main.py") is False


def test_build_repo_map_python_ast_and_multilang(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / ".env").write_text("TOKEN=SECRET", encoding="utf-8")
    (ws / "app.py").write_text(
        "class Engine:\n    def run(self):\n        pass\ndef helper():\n    return 1\n",
        encoding="utf-8",
    )
    (ws / "util.js").write_text("export function computeSum(a, b) { return a + b; }\n", encoding="utf-8")
    (ws / "lib.rs").write_text("pub struct Config {}\npub fn init_app() {}\n", encoding="utf-8")

    rmap = build_repo_map(ws)
    assert "app.py" in rmap and "class Engine(run)" in rmap and "def helper()" in rmap
    assert "util.js" in rmap and "fn computeSum" in rmap
    assert "lib.rs" in rmap and "type Config" in rmap and "fn init_app" in rmap
    assert ".env" not in rmap
