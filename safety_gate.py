"""JARVIS EVOLVE — Phase D1: Centralized Safety Gate (clean-room Python implementation).

Evaluates every tool action before execution using SAFE / ASK / BLOCK decisions.

Key design guarantees:
  - Normalizes paths and resolves symlinks/junctions before rule matching.
  - Protects secrets, SSH/cloud credentials, browser cookies/logins, Windows
    Credential Manager, Startup folders, sensitive registry paths, and system dirs.
  - Blocks or requests authorization for destructive file ops, registry edits,
    scheduled tasks, disk partitioning, encoded PowerShell, download-and-execute,
    and unapproved app control.
  - Preserves compatibility with all 19 existing allowlisted JARVIS tools.
  - Includes a bound, expiring PendingAuthorizationStore so ASK approvals are
    tied strictly to exact (tool_name, args_hash, context_id) and never reused.
"""

from __future__ import annotations

import os
import re
import threading
import time
import urllib.parse
import uuid
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Optional

from loop_guard import compute_args_hash, redact_sensitive
from tools import APP_MAP, CLOSE_APP_MAP, PROJECTS_DIR, WEBSITE_MAP


class SafetyDecision(str, Enum):
    SAFE = "SAFE"
    ASK = "ASK"
    BLOCK = "BLOCK"


@dataclass(frozen=True)
class SafetyVerdict:
    decision: SafetyDecision
    reason: str
    risk_category: str
    sanitized_description: str

    @property
    def is_allowed(self) -> bool:
        return self.decision == SafetyDecision.SAFE

    @property
    def needs_confirmation(self) -> bool:
        return self.decision == SafetyDecision.ASK

    @property
    def is_blocked(self) -> bool:
        return self.decision == SafetyDecision.BLOCK


# ---------- Protected Resource Patterns (forward-slash normalized) ----------

SECRET_PATH_PATTERNS = [
    re.compile(r"(^|/)\.env(\.[\w\-]+)?$", re.IGNORECASE),
    re.compile(r"(^|/)\.ssh(/|$)", re.IGNORECASE),
    re.compile(r"(^|/)\.gnupg(/|$)", re.IGNORECASE),
    re.compile(r"(^|/)\.aws(/|$)", re.IGNORECASE),
    re.compile(r"(^|/)\.azure(/|$)", re.IGNORECASE),
    re.compile(r"(^|/)\.kube/config$", re.IGNORECASE),
    re.compile(r"(^|/)\.docker/config\.json$", re.IGNORECASE),
    re.compile(r"(^|/)\.(netrc|npmrc|pypirc|git-credentials)$", re.IGNORECASE),
    re.compile(r"(^|/)\.config/(gh|gcloud)(/|$)", re.IGNORECASE),
    re.compile(r"(^|/)id_(rsa|ed25519|ecdsa|dsa)(\.pub)?$", re.IGNORECASE),
    re.compile(r"\.(pem|p12|pfx|key|keystore|jks)$", re.IGNORECASE),
    re.compile(r"(^|/)AppData/(Roaming/Microsoft/(Credentials|Protect|Crypto)|Local/Microsoft/Credentials)(/|$)", re.IGNORECASE),
    re.compile(r"/(User Data|Profiles)/.*/(Cookies|Login Data|Web Data|logins\.json|key4\.db|cert9\.db)(-journal)?$", re.IGNORECASE),
    re.compile(r"(^|/)(Cookies|Login Data|cookies\.sqlite|logins\.json|key4\.db)$", re.IGNORECASE),
]

PROTECTED_SYSTEM_PATTERNS = [
    re.compile(r"/Start Menu/Programs/Startup(/|$)", re.IGNORECASE),
    re.compile(r"(^|/)Documents/(Windows)?PowerShell/.*profile\.ps1$", re.IGNORECASE),
    re.compile(r"^[a-z]:/(Windows|Program Files( \(x86\))?|ProgramData)(/|$)", re.IGNORECASE),
]

SENSITIVE_REGISTRY_RE = re.compile(
    r"\b(HKLM|HKEY_LOCAL_MACHINE|HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\(Run|RunOnce|Policies)|"
    r"HKCR|HKEY_CLASSES_ROOT|CurrentControlSet\\Services)\b",
    re.IGNORECASE,
)

# Secret-value detector so JARVIS never persists raw API keys in notes/facts
RAW_SECRET_VALUE_RE = re.compile(
    r"\b(AIza[0-9A-Za-z_\-]{20,}|AQ\.[0-9A-Za-z_\-]{20,}|sk-[0-9A-Za-z_\-]{20,}|"
    r"ghp_[0-9A-Za-z]{20,}|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----)\b"
)

# ---------- Dangerous Command Patterns ----------

BLOCKED_COMMAND_RULES: list[tuple[re.Pattern[str], str, str]] = [
    (
        re.compile(r"\b(format(\.com)?|diskpart|bcdedit|vssadmin\s+delete|wbadmin\s+delete|fdisk|mkfs)\b", re.IGNORECASE),
        "disk_partitioning",
        "Disk partitioning or boot/backup destruction is never permitted.",
    ),
    (
        re.compile(r"\b(powershell|pwsh)(\.exe)?\b.*(\s-e(nc(odedcommand)?)?\b|\s-encodedcommand\b)", re.IGNORECASE),
        "encoded_powershell",
        "Encoded PowerShell commands are blocked for security.",
    ),
    (
        re.compile(r"\b(iex\b|invoke-expression|downloadstring|downloadfile)\b", re.IGNORECASE),
        "download_and_execute",
        "Downloading and executing remote code is blocked.",
    ),
    (
        re.compile(r"\b(curl|wget|iwr|invoke-webrequest)\b.*\|\s*(sh|bash|pwsh|powershell|cmd|iex)\b", re.IGNORECASE),
        "download_and_execute",
        "Piping remote content into a shell or interpreter is blocked.",
    ),
    (
        re.compile(r"\breg(\.exe)?\s+(add|delete|import|restore|load|copy)\b", re.IGNORECASE),
        "registry_modification",
        "Direct Windows registry modification is blocked.",
    ),
    (
        re.compile(r"\b(set-itemproperty|new-itemproperty|remove-itemproperty|new-item|remove-item)\b.*\b(hklm:|hkcu:\\software\\microsoft\\windows\\currentversion\\run)\b", re.IGNORECASE),
        "registry_modification",
        "Modifying sensitive Windows registry keys is blocked.",
    ),
    (
        re.compile(r"\b(schtasks|register-scheduledtask|unregister-scheduledtask|crontab)\b", re.IGNORECASE),
        "scheduled_task",
        "Creating or deleting scheduled tasks is blocked.",
    ),
    (
        re.compile(r"\b(rm\s+-[a-z]*r[a-z]*f?|del\s+/[sqf]+|rmdir\s+/s|rd\s+/s|remove-item\b.*-recurse|cipher\s+/w|shred|srm)\b", re.IGNORECASE),
        "destructive_file_op",
        "Recursive or destructive file deletion is blocked.",
    ),
]

DANGEROUS_URL_SCHEMES = ("file", "javascript", "vbscript", "data", "ftp")

FILE_OR_SHELL_TOOLS = {
    "run_command",
    "shell_exec",
    "execute_command",
    "powershell",
    "read_file",
    "write_file",
    "delete_file",
    "remove_file",
    "move_file",
    "list_dir",
}

APPROVED_APPS = frozenset(k.lower() for k in APP_MAP.keys())
APPROVED_CLOSE_APPS = frozenset(k.lower() for k in CLOSE_APP_MAP.keys())


def _to_posix(path_str: str) -> str:
    return path_str.replace("\\", "/").strip()


def _path_candidates(raw_path: str) -> list[str]:
    """Return both normalized logical path and symlink-resolved path."""
    expanded = os.path.expanduser(str(raw_path or "").strip())
    norm_logical = _to_posix(os.path.normpath(expanded))
    candidates = [norm_logical]
    try:
        resolved = _to_posix(str(Path(expanded).resolve(strict=False)))
        if resolved.lower() != norm_logical.lower():
            candidates.append(resolved)
    except Exception:
        pass
    return candidates


def _check_protected_path(raw_path: str) -> Optional[tuple[str, str]]:
    """Return (risk_category, reason) if path or its symlink target is protected."""
    if not raw_path or not str(raw_path).strip():
        return None
    for cand in _path_candidates(raw_path):
        for pat in SECRET_PATH_PATTERNS:
            if pat.search(cand):
                return ("secret_access", f"Access to protected secret or credential path '{cand}' is blocked.")
        for pat in PROTECTED_SYSTEM_PATTERNS:
            if pat.search(cand):
                return ("protected_system_path", f"Access to protected system or startup path '{cand}' is blocked.")
    return None


def _is_within_dir(target: Path, parent: Path) -> bool:
    """True when resolved target sits strictly inside or equals resolved parent."""
    try:
        res_target = target.resolve(strict=False)
        res_parent = parent.resolve(strict=False)
        res_target.relative_to(res_parent)
        return True
    except ValueError:
        return False


def _sanitize_desc(tool_name: str, args: dict[str, Any]) -> str:
    safe_args = redact_sensitive(args)
    parts = [f"{k}={v!r}" for k, v in list(safe_args.items())[:4]]
    joined = ", ".join(parts)
    return f"{tool_name}({joined})"[:180]


def evaluate_tool_action(
    tool_name: str,
    arguments: Optional[dict[str, Any]] = None,
    context: Optional[dict[str, Any]] = None,
) -> SafetyVerdict:
    """Evaluate a tool call and return a structured SAFE / ASK / BLOCK decision."""
    name = (tool_name or "").strip().lower()
    args = dict(arguments or {})
    ctx = dict(context or {})
    desc = _sanitize_desc(name, args)

    # 1. Screen vision always requires explicit authorization
    if name == "look_at_screen":
        if args.get("authorized") is True:
            return SafetyVerdict(
                SafetyDecision.SAFE,
                "Explicit user authorization provided for screen capture.",
                "screen_vision",
                desc,
            )
        return SafetyVerdict(
            SafetyDecision.ASK,
            "Screen capture requires explicit user authorization before transmitting a screenshot.",
            "screen_vision_unauth",
            desc,
        )

    # 2. App launcher: approved allowlist is SAFE; unknown apps need ASK
    if name == "open_app":
        app_name = str(args.get("app_name", "")).strip().lower()
        if not app_name:
            return SafetyVerdict(SafetyDecision.BLOCK, "Empty app name.", "invalid_input", desc)
        if app_name in APPROVED_APPS:
            return SafetyVerdict(SafetyDecision.SAFE, "Approved allowlisted application.", "approved_app", desc)
        return SafetyVerdict(
            SafetyDecision.ASK,
            f"Application '{app_name}' is not in the approved allowlist.",
            "unapproved_app",
            desc,
        )

    # 2b. App closer: only safe non-forced closing of allowlisted user apps
    if name == "close_app":
        app_name = str(args.get("app_name", "")).strip().lower()
        if not app_name:
            return SafetyVerdict(SafetyDecision.BLOCK, "Empty app name.", "invalid_input", desc)
        if app_name in APPROVED_CLOSE_APPS:
            return SafetyVerdict(SafetyDecision.SAFE, "Graceful close of allowlisted user app.", "approved_close_app", desc)
        return SafetyVerdict(
            SafetyDecision.BLOCK,
            f"Closing '{app_name}' is blocked; only safe allowlisted user apps may be closed.",
            "blocked_close_app",
            desc,
        )

    # 3. Website opener: block dangerous URL schemes and local file paths
    if name == "open_website":
        raw_url = str(args.get("url_or_name", "")).strip()
        if not raw_url:
            return SafetyVerdict(SafetyDecision.BLOCK, "Empty URL.", "invalid_input", desc)
        lower = raw_url.lower()
        if lower in WEBSITE_MAP:
            return SafetyVerdict(SafetyDecision.SAFE, "Approved website shortcut.", "approved_website", desc)
        parsed = urllib.parse.urlparse(raw_url)
        if parsed.scheme and parsed.scheme.lower() in DANGEROUS_URL_SCHEMES:
            return SafetyVerdict(
                SafetyDecision.BLOCK,
                f"URL scheme '{parsed.scheme}:' is blocked for safety.",
                "dangerous_url_scheme",
                desc,
            )
        return SafetyVerdict(SafetyDecision.SAFE, "Standard web navigation.", "web_navigation", desc)

    # 4. Project opener: prevent path traversal & symlink escape outside PROJECTS_DIR
    if name == "open_project":
        proj_name = str(args.get("name", "")).strip()
        if not proj_name:
            return SafetyVerdict(SafetyDecision.BLOCK, "Empty project name.", "invalid_input", desc)
        proj_root = Path(ctx.get("projects_dir", PROJECTS_DIR))
        # Reject explicit path separators attempting to leave PROJECTS_DIR
        candidate = proj_root / proj_name
        prot = _check_protected_path(str(candidate))
        if prot is not None:
            return SafetyVerdict(SafetyDecision.BLOCK, prot[1], prot[0], desc)
        if not _is_within_dir(candidate, proj_root):
            return SafetyVerdict(
                SafetyDecision.BLOCK,
                "Project path resolves outside the approved projects directory.",
                "path_traversal",
                desc,
            )
        return SafetyVerdict(SafetyDecision.SAFE, "Approved project folder.", "approved_project", desc)

    # 5. Memory / note persistence: never store raw API keys or private keys
    if name in ("remember_fact", "take_note"):
        combined = " ".join(str(v) for v in args.values())
        if RAW_SECRET_VALUE_RE.search(combined):
            return SafetyVerdict(
                SafetyDecision.BLOCK,
                "Refusing to store what looks like a raw API key or private key in plain notes/memory.",
                "secret_exposure",
                f"{name}([REDACTED])",
            )
        return SafetyVerdict(SafetyDecision.SAFE, "Safe local memory/note write.", "memory_write", desc)

    # 6. Shell / file / registry / destructive tool checks (future-proof boundary)
    if name in FILE_OR_SHELL_TOOLS or any(k in args for k in ("command", "cmd", "script", "path", "file_path", "target_path")):
        # Check any path-like arguments first
        for key in ("path", "file_path", "target_path", "source", "destination", "dest"):
            val = args.get(key)
            if isinstance(val, str) and val.strip():
                prot = _check_protected_path(val)
                if prot is not None:
                    return SafetyVerdict(SafetyDecision.BLOCK, prot[1], prot[0], desc)
                if name in ("delete_file", "remove_file"):
                    return SafetyVerdict(
                        SafetyDecision.ASK,
                        f"Deleting '{val}' requires explicit user confirmation.",
                        "destructive_file_op",
                        desc,
                    )

        # Check command-like arguments
        for key in ("command", "cmd", "script"):
            val = args.get(key)
            if isinstance(val, str) and val.strip():
                for pat, category, reason in BLOCKED_COMMAND_RULES:
                    if pat.search(val):
                        return SafetyVerdict(SafetyDecision.BLOCK, reason, category, desc)
                if SENSITIVE_REGISTRY_RE.search(val):
                    return SafetyVerdict(
                        SafetyDecision.BLOCK,
                        "Accessing sensitive Windows registry locations is blocked.",
                        "registry_modification",
                        desc,
                    )
                # Extract obvious quoted or token paths inside command for secret check
                for token in re.findall(r'["\']([^"\']+)["\']|([A-Za-z]:\\[^\s;|&]+|~/[^\s;|&]+|\.env(?:\.[\w\-]+)?)', val):
                    tok_path = token[0] or token[1]
                    prot = _check_protected_path(tok_path)
                    if prot is not None:
                        return SafetyVerdict(SafetyDecision.BLOCK, prot[1], prot[0], desc)
                return SafetyVerdict(
                    SafetyDecision.ASK,
                    "Arbitrary shell execution requires explicit user authorization.",
                    "unrestricted_shell",
                    desc,
                )

        if name in ("write_file", "move_file"):
            return SafetyVerdict(
                SafetyDecision.ASK,
                f"File modification via '{name}' requires explicit user authorization.",
                "file_modification",
                desc,
            )

    # 7. Existing safe allowlisted tools
    SAFE_BUILTIN_TOOLS = {
        "search_google",
        "search_youtube",
        "media_control",
        "get_system_status",
        "read_notes",
        "recall_fact",
        "forget_fact",
        "list_memories",
        "add_reminder",
        "list_reminders",
        "list_projects",
        "lock_laptop",
        "web_search",
        "search_second_brain",
        "summarize_knowledge",
        "index_second_brain",
        "enter_standby",
        "schedule_job",
        "list_jobs",
        "manage_job",
    }
    if name in SAFE_BUILTIN_TOOLS:
        return SafetyVerdict(SafetyDecision.SAFE, "Approved safe JARVIS tool.", "builtin_safe", desc)

    # Default fail-safe: unknown tools require confirmation instead of running blindly
    return SafetyVerdict(
        SafetyDecision.ASK,
        f"Tool '{name}' is not pre-approved and requires explicit user confirmation.",
        "unknown_tool",
        desc,
    )


# ---------- Bound, Expiring Authorization Store for ASK Decisions ----------

@dataclass
class PendingAuthorization:
    auth_id: str
    tool_name: str
    args_hash: str
    context_id: str
    reason: str
    risk_category: str
    sanitized_description: str
    created_at: float
    expires_at: float
    approved: bool = False
    consumed: bool = False


class PendingAuthorizationStore:
    """Stores pending ASK authorizations bound strictly to exact action + context.

    Guarantees:
      - Approvals expire automatically after `ttl_sec`.
      - Approval is bound to (tool_name, args_hash, context_id).
      - Modified arguments or changed context reject reuse.
      - Single-use consumption prevents replay.
    """

    def __init__(self, ttl_sec: float = 60.0):
        self.ttl_sec = ttl_sec
        self._lock = threading.RLock()
        self._pending: dict[str, PendingAuthorization] = {}

    def _prune_expired(self, now: float) -> None:
        expired = [k for k, v in self._pending.items() if now >= v.expires_at or v.consumed]
        for k in expired:
            self._pending.pop(k, None)

    def create_request(
        self,
        tool_name: str,
        arguments: Optional[dict[str, Any]],
        context_id: str,
        verdict: SafetyVerdict,
    ) -> PendingAuthorization:
        now = time.monotonic()
        norm_tool = (tool_name or "").strip().lower()
        args_hash = compute_args_hash(norm_tool, arguments)
        auth_id = uuid.uuid4().hex[:12]
        req = PendingAuthorization(
            auth_id=auth_id,
            tool_name=norm_tool,
            args_hash=args_hash,
            context_id=str(context_id or "default"),
            reason=verdict.reason,
            risk_category=verdict.risk_category,
            sanitized_description=verdict.sanitized_description,
            created_at=now,
            expires_at=now + self.ttl_sec,
        )
        with self._lock:
            self._prune_expired(now)
            self._pending[auth_id] = req
        return req

    def approve(self, auth_id: str) -> bool:
        now = time.monotonic()
        with self._lock:
            self._prune_expired(now)
            req = self._pending.get(auth_id)
            if req is None or req.consumed or now >= req.expires_at:
                return False
            req.approved = True
            return True

    def deny(self, auth_id: str) -> bool:
        with self._lock:
            return self._pending.pop(auth_id, None) is not None

    def consume_if_authorized(
        self,
        tool_name: str,
        arguments: Optional[dict[str, Any]],
        context_id: str,
        auth_id: Optional[str] = None,
    ) -> bool:
        """Consume an exact matching unexpired approval, or return False."""
        now = time.monotonic()
        norm_tool = (tool_name or "").strip().lower()
        args_hash = compute_args_hash(norm_tool, arguments)
        ctx = str(context_id or "default")

        with self._lock:
            self._prune_expired(now)
            candidates = (
                [self._pending[auth_id]] if auth_id and auth_id in self._pending else list(self._pending.values())
            )
            for req in candidates:
                if (
                    req.approved
                    and not req.consumed
                    and now < req.expires_at
                    and req.tool_name == norm_tool
                    and req.args_hash == args_hash
                    and req.context_id == ctx
                ):
                    req.consumed = True
                    self._pending.pop(req.auth_id, None)
                    return True
        return False

    def pending_count(self) -> int:
        with self._lock:
            self._prune_expired(time.monotonic())
            return len(self._pending)


default_auth_store = PendingAuthorizationStore(ttl_sec=60.0)
