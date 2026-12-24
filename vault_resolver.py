"""JARVIS EVOLVE — Phase E: Safe Local Vault & Folder Resolver.

Privacy-first, read-only root management for Obsidian vaults and personal notes
folders:
  - Never assumes an Obsidian installation path.
  - Never scans the entire C: drive or folders outside configured roots.
  - Resolves symlinks/junctions safely and blocks escapes outside approved roots.
  - Skips hidden/system folders and sensitive credential/secret paths.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Optional

from safety_gate import _check_protected_path

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_CONFIG_PATH = BASE_DIR / "second_brain_config.json"

SUPPORTED_EXTENSIONS = frozenset({".md", ".txt", ".pdf", ".docx", ".html"})

SKIP_DIR_NAMES = frozenset({
    ".git",
    ".obsidian",
    ".trash",
    ".vscode",
    ".idea",
    "__pycache__",
    "node_modules",
    ".venv",
    "venv",
    "appdata",
})


def _is_drive_root(path: Path) -> bool:
    try:
        resolved = path.resolve(strict=False)
        return resolved == resolved.parent
    except Exception:
        return False


def _is_within_root(target: Path, root: Path) -> bool:
    try:
        target.resolve(strict=False).relative_to(root.resolve(strict=False))
        return True
    except ValueError:
        return False


def validate_vault_root(raw_path: str | Path) -> tuple[bool, Optional[Path], str]:
    """Validate that a user-configured knowledge root is safe to read."""
    if not raw_path or not str(raw_path).strip():
        return False, None, "Empty folder path."
    expanded = Path(os.path.expanduser(str(raw_path).strip()))
    if not expanded.is_absolute():
        return False, None, "Knowledge folder path must be an absolute path."
    if _is_drive_root(expanded):
        return False, None, "Refusing to index an entire drive root."
    prot = _check_protected_path(str(expanded))
    if prot is not None:
        return False, None, prot[1]
    resolved = expanded.resolve(strict=False)
    if not resolved.exists() or not resolved.is_dir():
        return False, None, f"Folder does not exist or is not a directory: {resolved}"
    return True, resolved, ""


@dataclass
class ScanResult:
    files: list[tuple[Path, Path, str]] = field(default_factory=list)  # (root, full_path, relative_path)
    skipped_unsupported: int = 0
    skipped_sensitive: int = 0
    skipped_outside_root: int = 0
    unavailable_roots: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


class VaultResolver:
    """Manages explicitly configured read-only knowledge roots."""

    def __init__(self, config_path: Path | str = DEFAULT_CONFIG_PATH, roots: Optional[Iterable[str | Path]] = None):
        self.config_path = Path(config_path)
        self._explicit_roots: Optional[list[Path]] = None
        if roots is not None:
            self._explicit_roots = []
            for r in roots:
                ok, resolved, _ = validate_vault_root(r)
                if ok and resolved is not None and resolved not in self._explicit_roots:
                    self._explicit_roots.append(resolved)

    def _raw_configured_roots(self) -> list[str]:
        if self._explicit_roots is not None:
            return [str(r) for r in self._explicit_roots]
        if not self.config_path.exists():
            return []
        try:
            data = json.loads(self.config_path.read_text(encoding="utf-8"))
            raw_list = data.get("roots", []) if isinstance(data, dict) else []
            return [str(x) for x in raw_list if str(x).strip()]
        except Exception:
            return []

    def get_roots(self) -> list[Path]:
        if self._explicit_roots is not None:
            return list(self._explicit_roots)
        out: list[Path] = []
        for entry in self._raw_configured_roots():
            ok, resolved, _ = validate_vault_root(entry)
            if ok and resolved is not None and resolved not in out:
                out.append(resolved)
        return out

    def save_roots(self, roots: Iterable[str | Path]) -> tuple[list[str], list[str]]:
        accepted: list[str] = []
        rejected: list[str] = []
        for r in roots:
            ok, resolved, reason = validate_vault_root(r)
            if ok and resolved is not None:
                s = str(resolved)
                if s not in accepted:
                    accepted.append(s)
            else:
                rejected.append(f"{r}: {reason}")
        self.config_path.write_text(json.dumps({"roots": accepted}, indent=2), encoding="utf-8")
        if self._explicit_roots is not None:
            self._explicit_roots = [Path(s) for s in accepted]
        return accepted, rejected

    def scan(self) -> ScanResult:
        """Recursively enumerate supported files inside approved roots only."""
        result = ScanResult()
        raw_roots = self._raw_configured_roots()
        valid_roots: list[Path] = []
        for entry in raw_roots:
            ok, resolved, reason = validate_vault_root(entry)
            if not ok or resolved is None:
                result.unavailable_roots.append(entry)
                result.errors.append(f"Unavailable root '{entry}': {reason}")
                continue
            if resolved not in valid_roots:
                valid_roots.append(resolved)

        def _on_walk_error(err: OSError) -> None:
            result.errors.append(f"Access error during scan: {err}")

        for root in valid_roots:
            if not root.exists():
                result.unavailable_roots.append(str(root))
                result.errors.append(f"Missing root: {root}")
                continue
            try:
                walker = os.walk(root, followlinks=False, onerror=_on_walk_error)
                for dirpath, dirnames, filenames in walker:
                    current_dir = Path(dirpath)
                    # Filter hidden/system directories in-place so os.walk skips them
                    dirnames[:] = [
                        d for d in dirnames
                        if not d.startswith(".") and d.lower() not in SKIP_DIR_NAMES
                    ]
                    for fname in filenames:
                        if fname.startswith("."):
                            result.skipped_sensitive += 1
                            continue
                        fpath = current_dir / fname
                        # Refuse symlinks escaping the approved root
                        try:
                            resolved_file = fpath.resolve(strict=True)
                        except Exception:
                            continue
                        if not _is_within_root(resolved_file, root):
                            result.skipped_outside_root += 1
                            continue
                        if _check_protected_path(str(resolved_file)) is not None:
                            result.skipped_sensitive += 1
                            continue
                        ext = resolved_file.suffix.lower()
                        if ext not in SUPPORTED_EXTENSIONS:
                            result.skipped_unsupported += 1
                            continue
                        rel = fpath.relative_to(root).as_posix()
                        result.files.append((root, resolved_file, rel))
            except PermissionError as exc:
                result.unavailable_roots.append(str(root))
                result.errors.append(f"Permission denied scanning '{root}': {exc}")
        return result
