"""Extracted MainWindow checkpoint, diff & palette action helpers (modularization)."""

from typing import Any

from PySide6.QtWidgets import QMessageBox

from core.agent import OLLAMA_MODEL_MAPPING
from core.i18n import t
from core.model_registry import ModelRegistry
from ui.command_palette import CommandPaletteDialog
from ui.diff_preview_dialog import DiffPreviewDialog
from ui.guide_dialog import GuideDialog
from ui.model_context_dialog import ModelContextDialog


def open_latest_diff_tab(window: Any) -> None:
    ckpts = window.agent.checkpoint_store.list_checkpoints(limit=1)
    if not ckpts:
        window.activity_panel.record_event("checkpoint", t("editor_no_checkpoint"))
        window.chat_panel.append_message(t("system_sender"), t("editor_no_checkpoint"), is_user=False)
        return
    tid = ckpts[0]["task_id"]
    diff_text = window.agent.checkpoint_store.unified_diff(tid)
    dlg = DiffPreviewDialog(
        t("diff_title_latest"),
        diff_text,
        summary=f"Task: {tid}",
        confirm_label=t("diff_btn_close"),
        parent=window,
    )
    dlg.exec()


def open_checkpoint_rollback_dialog(window: Any) -> None:
    ckpts = window.agent.checkpoint_store.list_checkpoints(limit=1)
    if not ckpts:
        window.activity_panel.record_event("checkpoint", t("editor_no_checkpoint"))
        window.chat_panel.append_message(t("system_sender"), t("editor_no_checkpoint"), is_user=False)
        return
    tid = ckpts[0]["task_id"]
    preview = window.agent.checkpoint_store.preview_restore(tid)
    if not preview.get("success"):
        window.chat_panel.append_message(t("error_sender"), str(preview.get("error", "Error")))
        return

    has_conflicts = bool(preview.get("has_conflicts"))
    warning_text = (
        t("diff_conflict_warning", files=", ".join(preview.get("conflict_files", [])))
        if has_conflicts
        else ""
    )
    dlg = DiffPreviewDialog(
        t("diff_title_rollback"),
        preview.get("combined_diff", ""),
        summary=f"Task: {tid} ({len(preview.get('files', []))} files)",
        confirm_label=t("diff_btn_force") if has_conflicts else t("diff_btn_confirm"),
        warning_text=warning_text,
        parent=window,
    )
    if dlg.exec() == DiffPreviewDialog.Accepted:
        res = window.agent.checkpoint_store.restore(tid, force=has_conflicts)
        if res.get("success"):
            msg = t("diff_restore_done", restored=len(res.get("restored", [])), deleted=len(res.get("deleted", [])))
            window.activity_panel.record_event("rollback", msg, {"task_id": tid})
            window.chat_panel.append_message(t("system_sender"), msg, is_user=False)
        else:
            err = str(res.get("error") or "; ".join(res.get("errors", [])))
            msg = t("diff_restore_error", error=err)
            window.activity_panel.record_event("rollback", msg, {"task_id": tid})
            window.chat_panel.append_message(t("error_sender"), msg)


def open_command_palette(window: Any, commands: list) -> None:
    dlg = CommandPaletteDialog(commands, parent=window)
    dlg.exec()


def open_guide_dialog(window: Any) -> None:
    dlg = GuideDialog(parent=window)
    dlg.exec()


def open_model_context_dialog(window: Any) -> bool:
    """Opens the quick live editor for the currently active model's Memory, Context & System Prompt."""
    entry_id = window.model_combo.currentData()
    entry = window.agent.model_registry.get_model(entry_id) if entry_id else None
    if not entry:
        QMessageBox.information(window, t("mcd_title"), t("mcd_no_active_model"))
        return False

    def _preview_prompt(draft_entry: dict) -> str:
        from core.prompt_builder import build_system_prompt
        from tools import get_workspace_dir

        class _DraftProxy:
            def __getattr__(self, name: str):
                return getattr(window.agent, name)

        proxy = _DraftProxy()
        proxy.custom_system_prompt = str(draft_entry.get("custom_system_prompt") or "").strip()
        proxy.model_memory = str(draft_entry.get("model_memory") or "").strip()
        proxy.active_num_ctx = int(draft_entry.get("max_ctx") or window.agent.active_num_ctx)
        proxy.num_ctx = proxy.active_num_ctx
        active_ws = str(window.agent.workspace_dir or get_workspace_dir())
        return build_system_prompt(proxy, active_ws)

    updated = {"ok": False}

    def _on_saved(saved_entry: dict):
        updated["ok"] = True
        window.agent.set_model_config(saved_entry)
        window.update_monitor()
        msg = t(
            "mcd_applied_chat",
            name=saved_entry.get("display_name", ""),
            ctx=int(saved_entry.get("max_ctx") or 0),
            temp=saved_entry.get("temperature", 0.3),
            mem_len=len(str(saved_entry.get("model_memory") or "")),
        )
        window.activity_panel.record_event("models", msg, {"model_id": saved_entry.get("id", "")})
        window.chat_panel.append_message(t("system_sender"), msg, is_user=False)

    dlg = ModelContextDialog(
        window.agent.model_registry,
        entry,
        prompt_preview_fn=_preview_prompt,
        parent=window,
    )
    dlg.model_config_updated.connect(_on_saved)
    dlg.exec()
    return updated["ok"]


def prune_ghost_models_quick(window: Any) -> int:
    """Scans Ollama & API keys, confirms removal of ghost models, and refreshes MainWindow."""
    installed, source = ModelRegistry.list_installed_ollama_tags()
    keys = window.agent.model_registry.load_api_keys()
    ghosts = window.agent.model_registry.find_ghost_models(
        installed_ollama=installed,
        api_keys=keys,
        ollama_mapping=OLLAMA_MODEL_MAPPING,
        include_unverified_local=False,
    )
    if not ghosts:
        msg = t("prune_none_msg")
        if source == "offline":
            msg = f"{msg}\n\n{t('prune_ollama_offline_note')}"
        QMessageBox.information(window, t("prune_none_title"), msg)
        return 0

    lines = []
    for g in ghosts[:12]:
        reason_key = "prune_reason_ollama" if g.get("ghost_reason") == "ollama_not_installed" else "prune_reason_key"
        lines.append(f"• {g.get('display_name', g.get('model_id', '?'))} ({t(reason_key)})")
    if len(ghosts) > 12:
        lines.append(f"• ... (+{len(ghosts) - 12})")

    prompt = t("prune_confirm_msg", count=len(ghosts), items="\n".join(lines))
    if source == "offline":
        prompt = f"{prompt}\n\n{t('prune_ollama_offline_note')}"

    reply = QMessageBox.question(
        window,
        t("prune_confirm_title"),
        prompt,
        QMessageBox.Yes | QMessageBox.No,
    )
    if reply != QMessageBox.Yes:
        return 0

    result = window.agent.model_registry.prune_ghost_models(
        installed_ollama=installed,
        api_keys=keys,
        ollama_mapping=OLLAMA_MODEL_MAPPING,
        include_unverified_local=False,
    )
    removed = int(result.get("removed_count", 0))
    window._refresh_model_combo(preserve_active=True)
    window._apply_model_at_index(window.model_combo.currentIndex(), announce=False)
    window.update_monitor()
    done_msg = t("prune_done_msg", count=removed, remaining=result.get("remaining_count", 0))
    window.activity_panel.record_event("models", done_msg, {"removed": removed})
    window.chat_panel.append_message(t("system_sender"), done_msg, is_user=False)
    return removed
