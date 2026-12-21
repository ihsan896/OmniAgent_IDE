"""3-Layer Extensibility Manager: SKILL.md + SHA-256 Add-ons + Unified tool_namespace."""

import hashlib
import json
import re
import stat
import threading
import time
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from core.atomic_io import atomic_write_bytes, atomic_write_json
from core.paths import ADDONS_DIR, SKILLS_DIR

MAX_SKILL_FILE_BYTES = 16 * 1024
MAX_ADDON_UNZIPPED_BYTES = 10 * 1024 * 1024
MAX_ADDON_ENTRIES = 200


def _safe_slug(raw: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]", "_", str(raw or "").strip()).strip("_").lower()
    return cleaned[:48] or "ext"


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _parse_skill_frontmatter(text: str, fallback_name: str) -> Dict[str, str]:
    name = fallback_name
    description = ""
    body = text.strip()
    if body.startswith("---"):
        parts = body.split("---", 2)
        if len(parts) == 3:
            fm, body_part = parts[1], parts[2].strip()
            for line in fm.splitlines():
                if ":" not in line:
                    continue
                k, v = line.split(":", 1)
                k_low = k.strip().lower()
                v_clean = v.strip().strip('"').strip("'")
                if k_low == "name" and v_clean:
                    name = v_clean
                elif k_low == "description" and v_clean:
                    description = v_clean
            body = body_part
    return {"name": name, "description": description, "body": body}


def _is_zip_entry_symlink(info: zipfile.ZipInfo) -> bool:
    mode = info.external_attr >> 16
    return stat.S_ISLNK(mode)


def _is_safe_zip_member_name(name: str) -> bool:
    if not name or name.startswith("/") or name.startswith("\\"):
        return False
    norm = name.replace("\\", "/")
    if re.match(r"^[A-Za-z]:", norm):
        return False
    parts = norm.split("/")
    if any(p == ".." for p in parts):
        return False
    return True


class ExtensionsManager:
    """Manages prompt-only SKILL.md, SHA-256 verified Add-ons, and unified tool_namespace."""

    def __init__(
        self,
        skills_dir: Optional[Path] = None,
        addons_dir: Optional[Path] = None,
    ) -> None:
        self._lock = threading.RLock()
        self.skills_dir = Path(skills_dir) if skills_dir else SKILLS_DIR
        self.addons_dir = Path(addons_dir) if addons_dir else ADDONS_DIR
        self.skills_dir.mkdir(parents=True, exist_ok=True)
        self.addons_dir.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------
    # Layer 1: Prompt-only SKILL.md loader
    # ------------------------------------------------------------------
    def _scan_skills_root(self, root: Path, source: str) -> List[Dict[str, Any]]:
        found: List[Dict[str, Any]] = []
        if not root.exists() or not root.is_dir() or root.is_symlink():
            return found
        for child in sorted(root.iterdir()):
            if child.is_symlink() or not child.is_dir():
                continue
            skill_file = child / "SKILL.md"
            if not skill_file.exists() or skill_file.is_symlink() or not skill_file.is_file():
                continue
            try:
                if skill_file.stat().st_size > MAX_SKILL_FILE_BYTES:
                    continue
                raw = skill_file.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            meta = _parse_skill_frontmatter(raw, fallback_name=child.name)
            found.append({
                "name": meta["name"],
                "slug": _safe_slug(meta["name"]),
                "description": meta["description"],
                "body": meta["body"],
                "path": str(skill_file),
                "source": source,
            })
        return found

    def load_skills(self, workspace_dir: Optional[Union[str, Path]] = None) -> List[Dict[str, Any]]:
        with self._lock:
            by_slug: Dict[str, Dict[str, Any]] = {}
            for s in self._scan_skills_root(self.skills_dir, "data_root"):
                by_slug[s["slug"]] = s
            if workspace_dir:
                ws_skills = Path(workspace_dir) / ".omniagent" / "skills"
                for s in self._scan_skills_root(ws_skills, "workspace"):
                    by_slug[s["slug"]] = s
            return list(by_slug.values())

    def format_skills_for_prompt(
        self,
        workspace_dir: Optional[Union[str, Path]] = None,
        max_chars: int = 2400,
    ) -> str:
        skills = self.load_skills(workspace_dir=workspace_dir)
        if not skills:
            return ""
        lines = ["[INSTALLED SKILLS]:"]
        total = len(lines[0])
        for sk in skills:
            desc = f" — {sk['description']}" if sk.get("description") else ""
            snippet = str(sk.get("body") or "").strip()[:500]
            block = f"\n### Skill: {sk['name']}{desc}\n{snippet}"
            if total + len(block) > max_chars:
                lines.append("... (skills truncated for prompt budget)")
                break
            lines.append(block)
            total += len(block)
        return "\n".join(lines)

    # ------------------------------------------------------------------
    # Layer 2: Trusted SHA-256 Add-ons (zip-slip & size protected)
    # ------------------------------------------------------------------
    def install_addon_archive(
        self,
        zip_path: Union[str, Path],
        *,
        expected_sha256: str = "",
    ) -> Dict[str, Any]:
        archive = Path(zip_path)
        if not archive.exists() or not archive.is_file():
            return {"success": False, "error": f"Add-on archive not found: {archive}"}

        actual_sha = _sha256_file(archive).lower()
        exp = str(expected_sha256 or "").strip().lower()
        if exp and actual_sha != exp:
            return {
                "success": False,
                "error": f"SHA-256 mismatch: expected {exp[:16]}..., got {actual_sha[:16]}...",
                "reason": "sha256_mismatch",
            }

        try:
            with zipfile.ZipFile(archive, "r") as zf:
                infos = zf.infolist()
                if len(infos) > MAX_ADDON_ENTRIES:
                    return {
                        "success": False,
                        "error": f"Add-on exceeds max entry count ({MAX_ADDON_ENTRIES}).",
                        "reason": "too_many_entries",
                    }
                total_size = 0
                manifest_info: Optional[zipfile.ZipInfo] = None
                for info in infos:
                    if not _is_safe_zip_member_name(info.filename):
                        return {
                            "success": False,
                            "error": f"Unsafe archive path blocked (zip-slip): {info.filename}",
                            "reason": "zip_slip",
                        }
                    if _is_zip_entry_symlink(info):
                        return {
                            "success": False,
                            "error": f"Symlink entry blocked in add-on archive: {info.filename}",
                            "reason": "symlink_entry",
                        }
                    total_size += int(info.file_size or 0)
                    if total_size > MAX_ADDON_UNZIPPED_BYTES:
                        return {
                            "success": False,
                            "error": f"Add-on exceeds {MAX_ADDON_UNZIPPED_BYTES // (1024 * 1024)} MB limit.",
                            "reason": "too_large",
                        }
                    if info.filename.replace("\\", "/") == "addon.json":
                        manifest_info = info

                if manifest_info is None:
                    return {"success": False, "error": "Missing addon.json manifest.", "reason": "missing_manifest"}

                raw_manifest = zf.read(manifest_info).decode("utf-8")
                manifest = json.loads(raw_manifest)
                if not isinstance(manifest, dict) or not manifest.get("id") or not manifest.get("name"):
                    return {
                        "success": False,
                        "error": "addon.json must define 'id' and 'name'.",
                        "reason": "invalid_manifest",
                    }

                addon_id = _safe_slug(str(manifest["id"]))
                with self._lock:
                    dest_root = (self.addons_dir / addon_id).resolve(strict=False)
                    dest_root.mkdir(parents=True, exist_ok=True)
                    for info in infos:
                        if info.is_dir():
                            continue
                        target = (dest_root / info.filename).resolve(strict=False)
                        try:
                            target.relative_to(dest_root)
                        except ValueError:
                            return {
                                "success": False,
                                "error": f"Extraction path escaped add-on dir: {info.filename}",
                                "reason": "zip_slip",
                            }
                        target.parent.mkdir(parents=True, exist_ok=True)
                        atomic_write_bytes(target, zf.read(info), mode=0o600)

                    meta_record = {
                        **manifest,
                        "id": addon_id,
                        "sha256": actual_sha,
                        "installed_at": time.time(),
                    }
                    atomic_write_json(dest_root / "addon.json", meta_record, mode=0o600)
                    return {"success": True, "addon": meta_record, "path": str(dest_root)}
        except zipfile.BadZipFile:
            return {"success": False, "error": "Invalid zip archive.", "reason": "bad_zip"}
        except Exception as exc:
            return {"success": False, "error": f"Add-on install failed: {exc}"}

    def list_addons(self) -> List[Dict[str, Any]]:
        addons: List[Dict[str, Any]] = []
        with self._lock:
            if not self.addons_dir.exists():
                return addons
            for child in sorted(self.addons_dir.iterdir()):
                if child.is_symlink() or not child.is_dir():
                    continue
                mp = child / "addon.json"
                if not mp.exists() or mp.is_symlink():
                    continue
                try:
                    data = json.loads(mp.read_text(encoding="utf-8"))
                    if isinstance(data, dict) and data.get("id") and data.get("name"):
                        addons.append(data)
                except Exception:
                    continue
        return addons

    # ------------------------------------------------------------------
    # Layer 3: Unified tool_namespace (Built-ins + MCP + Add-ons + Skills)
    # ------------------------------------------------------------------
    def build_unified_tool_namespace(
        self,
        builtin_specs: List[Dict[str, Any]],
        *,
        mcp_manager: Any = None,
        workspace_dir: Optional[Union[str, Path]] = None,
        include_mutating: bool = True,
    ) -> Dict[str, Dict[str, Any]]:
        namespace: Dict[str, Dict[str, Any]] = {}

        for spec in builtin_specs or []:
            name = str(spec.get("name") or "").strip()
            if not name:
                continue
            key = f"builtin:{name}"
            namespace[key] = {
                "layer": "builtin",
                "name": name,
                "description": str(spec.get("description") or ""),
            }

        if mcp_manager is not None:
            try:
                for desc in mcp_manager.get_active_tools(include_mutating=include_mutating):
                    qname = str(desc.get("qualified_name") or "").strip()
                    if qname and qname not in namespace:
                        namespace[qname] = {
                            "layer": "mcp",
                            "name": qname,
                            "description": str(desc.get("description") or ""),
                        }
            except Exception:
                pass

        for addon in self.list_addons():
            aid = _safe_slug(str(addon.get("id")))
            for tool in addon.get("tools") or []:
                if not isinstance(tool, dict) or not tool.get("name"):
                    continue
                tslug = _safe_slug(str(tool["name"]))
                qname = f"addon__{aid}__{tslug}"
                if qname not in namespace:
                    namespace[qname] = {
                        "layer": "addon",
                        "name": qname,
                        "addon_id": aid,
                        "description": str(tool.get("description") or ""),
                    }

        for sk in self.load_skills(workspace_dir=workspace_dir):
            key = f"skill:{sk['slug']}"
            if key not in namespace:
                namespace[key] = {
                    "layer": "skill",
                    "name": sk["name"],
                    "description": sk.get("description", ""),
                    "source": sk.get("source", ""),
                }

        return namespace
