"""`.gitignore` / `.agentignore` matcher (hard secret protection) & low-token Repo-Map."""

import ast
import fnmatch
import os
import re
from pathlib import Path
from typing import Dict, Iterator, List, Tuple, Union

HARD_IGNORED_DIRS = frozenset({
    ".git",
    ".hg",
    ".svn",
    "node_modules",
    "venv",
    ".venv",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    "dist",
    "build",
})

HARD_SECRET_NAMES = frozenset({
    ".env",
    "keys.json",
    "keys.json.bak",
    "id_rsa",
    "id_ed25519",
    "id_ecdsa",
    ".netrc",
    ".npmrc",
    "credentials.json",
})
HARD_SECRET_PREFIXES = (".env.",)
HARD_SECRET_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".keystore")

MAX_SYMBOL_FILE_BYTES = 256 * 1024

_LANG_SYMBOL_PATTERNS: Dict[str, List[Tuple[str, re.Pattern[str]]]] = {
    ".js": [
        ("class", re.compile(r"^\s*(?:export\s+)?class\s+([A-Za-z_$][\w$]*)", re.M)),
        ("fn", re.compile(r"^\s*(?:export\s+)?(?:async\s+)?function\s+([A-Za-z_$][\w$]*)", re.M)),
        ("const", re.compile(r"^\s*(?:export\s+)?const\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?\([^)]*\)\s*=>", re.M)),
    ],
    ".ts": [
        ("class", re.compile(r"^\s*(?:export\s+)?class\s+([A-Za-z_$][\w$]*)", re.M)),
        ("iface", re.compile(r"^\s*(?:export\s+)?interface\s+([A-Za-z_$][\w$]*)", re.M)),
        ("fn", re.compile(r"^\s*(?:export\s+)?(?:async\s+)?function\s+([A-Za-z_$][\w$]*)", re.M)),
    ],
    ".tsx": [
        ("class", re.compile(r"^\s*(?:export\s+)?class\s+([A-Za-z_$][\w$]*)", re.M)),
        ("fn", re.compile(r"^\s*(?:export\s+)?(?:async\s+)?function\s+([A-Za-z_$][\w$]*)", re.M)),
    ],
    ".go": [
        ("type", re.compile(r"^\s*type\s+([A-Za-z_]\w*)\s+(?:struct|interface)", re.M)),
        ("fn", re.compile(r"^\s*func\s+(?:\([^)]+\)\s*)?([A-Za-z_]\w*)\s*\(", re.M)),
    ],
    ".rs": [
        ("type", re.compile(r"^\s*(?:pub\s+)?(?:struct|enum|trait)\s+([A-Za-z_]\w*)", re.M)),
        ("fn", re.compile(r"^\s*(?:pub\s+)?(?:async\s+)?fn\s+([A-Za-z_]\w*)", re.M)),
    ],
    ".java": [
        ("class", re.compile(r"^\s*(?:public|private|protected)?\s*(?:class|interface|enum)\s+([A-Za-z_]\w*)", re.M)),
    ],
    ".c": [
        ("fn", re.compile(r"^[A-Za-z_][\w\s\*]*\s+([A-Za-z_]\w*)\s*\([^;]*\)\s*\{", re.M)),
    ],
    ".cpp": [
        ("class", re.compile(r"^\s*(?:class|struct)\s+([A-Za-z_]\w*)", re.M)),
        ("fn", re.compile(r"^[A-Za-z_][\w\s\*:<>&]*\s+([A-Za-z_]\w*)\s*\([^;]*\)\s*\{", re.M)),
    ],
    ".sh": [
        ("fn", re.compile(r"^\s*(?:function\s+)?([A-Za-z_]\w*)\s*\(\s*\)\s*\{", re.M)),
    ],
}


def is_hard_secret_or_vcs(rel_path: str) -> bool:
    """Returns True for secrets or VCS/dependency dirs that `!` negation rules can NEVER override."""
    norm = str(rel_path or "").replace("\\", "/").strip("/")
    if not norm:
        return False
    parts = [p for p in norm.split("/") if p and p != "."]
    if any(part in HARD_IGNORED_DIRS for part in parts):
        return True
    name = parts[-1].lower()
    if name in HARD_SECRET_NAMES:
        return True
    if any(name.startswith(p) for p in HARD_SECRET_PREFIXES):
        return True
    if any(name.endswith(s) for s in HARD_SECRET_SUFFIXES):
        return True
    return False


def _match_rule(pattern: str, rel_posix: str, is_dir: bool, dir_only: bool, anchored: bool) -> bool:
    if dir_only and not is_dir:
        # Also match descendants inside ignored directory
        parts = rel_posix.split("/")
        return any(fnmatch.fnmatch(part, pattern) for part in parts[:-1])
    if anchored or "/" in pattern:
        if fnmatch.fnmatch(rel_posix, pattern):
            return True
        if dir_only and rel_posix.startswith(pattern.rstrip("/") + "/"):
            return True
        return False
    parts = rel_posix.split("/")
    return any(fnmatch.fnmatch(part, pattern) for part in parts) or fnmatch.fnmatch(rel_posix, pattern)


class WorkspaceIgnoreMatcher:
    """Evaluates `.gitignore` + `.agentignore` with non-overridable secret & VCS exclusions."""

    def __init__(self, workspace_dir: Union[str, Path]) -> None:
        self.workspace_dir = Path(workspace_dir).expanduser().resolve(strict=False)
        self._rules: List[Tuple[bool, str, bool, bool]] = []  # (negated, pattern, dir_only, anchored)
        self._load_ignore_file(self.workspace_dir / ".gitignore")
        self._load_ignore_file(self.workspace_dir / ".agentignore")

    def _load_ignore_file(self, path: Path) -> None:
        if not path.exists() or not path.is_file() or path.is_symlink():
            return
        try:
            lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
        except OSError:
            return
        for raw in lines:
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            negated = False
            if line.startswith("!"):
                negated = True
                line = line[1:].strip()
            if not line:
                continue
            anchored = line.startswith("/")
            if anchored:
                line = line.lstrip("/")
            dir_only = line.endswith("/")
            if dir_only:
                line = line.rstrip("/")
            if line:
                self._rules.append((negated, line, dir_only, anchored))

    def is_ignored(self, rel_path: Union[str, Path], is_dir: bool = False) -> bool:
        norm = str(rel_path or "").replace("\\", "/").strip("/")
        if not norm:
            return False
        # Non-overridable protection: secrets and .git/ can NEVER be un-ignored by `!` rules
        if is_hard_secret_or_vcs(norm):
            return True
        ignored = False
        for negated, pattern, dir_only, anchored in self._rules:
            if _match_rule(pattern, norm, is_dir=is_dir, dir_only=dir_only, anchored=anchored):
                ignored = not negated
        return ignored

    def iter_files(self, max_files: int = 1000) -> Iterator[Path]:
        if not self.workspace_dir.exists() or not self.workspace_dir.is_dir():
            return
        yielded = 0
        for root, dirs, files in os.walk(self.workspace_dir, followlinks=False):
            root_path = Path(root)
            rel_root = root_path.relative_to(self.workspace_dir)
            kept_dirs = []
            for d in sorted(dirs):
                d_path = root_path / d
                if d_path.is_symlink():
                    continue
                rel_d = (rel_root / d).as_posix() if str(rel_root) != "." else d
                if not self.is_ignored(rel_d, is_dir=True):
                    kept_dirs.append(d)
            dirs[:] = kept_dirs

            for fname in sorted(files):
                fpath = root_path / fname
                if fpath.is_symlink():
                    continue
                rel_f = (rel_root / fname).as_posix() if str(rel_root) != "." else fname
                if self.is_ignored(rel_f, is_dir=False):
                    continue
                yield fpath
                yielded += 1
                if yielded >= max_files:
                    return


def extract_file_symbols(file_path: Union[str, Path], max_symbols: int = 20) -> List[str]:
    """Extracts compact symbol signatures from Python AST or multi-language regexes."""
    p = Path(file_path)
    if not p.exists() or not p.is_file() or p.is_symlink():
        return []
    try:
        if p.stat().st_size > MAX_SYMBOL_FILE_BYTES:
            return []
        text = p.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return []

    symbols: List[str] = []
    suffix = p.suffix.lower()
    if suffix == ".py":
        try:
            tree = ast.parse(text, filename=str(p))
        except SyntaxError:
            return []
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                methods = [
                    n.name for n in node.body
                    if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and not n.name.startswith("__")
                ][:6]
                if methods:
                    symbols.append(f"class {node.name}({', '.join(methods)})")
                else:
                    symbols.append(f"class {node.name}")
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                symbols.append(f"def {node.name}()")
            if len(symbols) >= max_symbols:
                break
        return symbols

    patterns = _LANG_SYMBOL_PATTERNS.get(suffix)
    if not patterns:
        return []
    seen = set()
    for kind, rx in patterns:
        for match in rx.finditer(text):
            name = match.group(1)
            sig = f"{kind} {name}"
            if sig not in seen:
                seen.add(sig)
                symbols.append(sig)
                if len(symbols) >= max_symbols:
                    return symbols
    return symbols


def build_repo_map(
    workspace_dir: Union[str, Path],
    *,
    max_files: int = 80,
    max_chars: int = 4000,
) -> str:
    """Builds a token-compact symbol map of the workspace respecting ignore/secret rules."""
    matcher = WorkspaceIgnoreMatcher(workspace_dir)
    ws_root = matcher.workspace_dir
    lines: List[str] = []
    total_chars = 0
    for fpath in matcher.iter_files(max_files=max_files):
        rel = fpath.relative_to(ws_root).as_posix()
        syms = extract_file_symbols(fpath)
        entry = f"{rel}: {', '.join(syms)}" if syms else rel
        if total_chars + len(entry) + 1 > max_chars:
            lines.append("... (repo-map truncated)")
            break
        lines.append(entry)
        total_chars += len(entry) + 1
    return "\n".join(lines)
