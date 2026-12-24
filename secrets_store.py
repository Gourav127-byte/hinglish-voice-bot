"""JARVIS EVOLVE — Phase D2: Encrypted Secret Store (Windows DPAPI via ctypes).

Clean-room pure-Python implementation using Windows `CryptProtectData` /
`CryptUnprotectData` (`CurrentUser` scope) directly through `ctypes`:
  - Zero external pip dependencies.
  - Zero PowerShell subprocess spawning (secrets never appear in argv).
  - Atomic JSON writes (temp file + os.replace).
  - No plaintext fallback on Windows: if DPAPI fails, saving raises an error.
"""

from __future__ import annotations

import base64
import ctypes
import ctypes.wintypes as wintypes
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Optional

NAME_RE = re.compile(r"^[a-z0-9_\-]{1,48}$")
DEFAULT_SECRETS_FILE = Path(__file__).resolve().parent / "secrets.dpapi.json"


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


def _dpapi_protect(plaintext: bytes) -> bytes:
    if sys.platform != "win32":
        raise RuntimeError("Windows DPAPI is only available on Windows.")
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    buf = ctypes.create_string_buffer(plaintext, len(plaintext))
    blob_in = _DATA_BLOB(len(plaintext), buf)
    blob_out = _DATA_BLOB()
    # CRYPTPROTECT_UI_FORBIDDEN = 0x1
    ok = crypt32.CryptProtectData(
        ctypes.byref(blob_in),
        "JARVIS Secret",
        None,
        None,
        None,
        0x1,
        ctypes.byref(blob_out),
    )
    if not ok:
        raise ctypes.WinError()
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


def _dpapi_unprotect(ciphertext: bytes) -> bytes:
    if sys.platform != "win32":
        raise RuntimeError("Windows DPAPI is only available on Windows.")
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    buf = ctypes.create_string_buffer(ciphertext, len(ciphertext))
    blob_in = _DATA_BLOB(len(ciphertext), buf)
    blob_out = _DATA_BLOB()
    ok = crypt32.CryptUnprotectData(
        ctypes.byref(blob_in),
        None,
        None,
        None,
        None,
        0x1,
        ctypes.byref(blob_out),
    )
    if not ok:
        raise ctypes.WinError()
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


class DPAPISecretStore:
    """Stores encrypted secrets for the current Windows user only."""

    def __init__(self, path: Optional[Path | str] = None, protect_fn=None, unprotect_fn=None):
        self.path = Path(path) if path is not None else DEFAULT_SECRETS_FILE
        self._protect = protect_fn or _dpapi_protect
        self._unprotect = unprotect_fn or _dpapi_unprotect

    @staticmethod
    def _validate_name(name: str) -> str:
        clean = (name or "").strip().lower()
        if not NAME_RE.match(clean):
            raise ValueError(f"Invalid secret name: {name!r}")
        return clean

    def _read_all(self) -> dict[str, str]:
        if not self.path.exists():
            return {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _write_all(self, data: dict[str, str]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(prefix=".secrets_", suffix=".tmp", dir=str(self.path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(data, fh, indent=2, sort_keys=True)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_path, self.path)
        except Exception:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise

    def set_secret(self, name: str, value: str) -> None:
        key = self._validate_name(name)
        if not isinstance(value, str) or not value:
            raise ValueError("Secret value must be a non-empty string.")
        sealed = self._protect(value.encode("utf-8"))
        encoded = base64.b64encode(sealed).decode("ascii")
        data = self._read_all()
        data[key] = encoded
        self._write_all(data)

    def get_secret(self, name: str) -> Optional[str]:
        key = self._validate_name(name)
        encoded = self._read_all().get(key)
        if not encoded:
            return None
        try:
            raw = base64.b64decode(encoded.encode("ascii"))
            return self._unprotect(raw).decode("utf-8")
        except Exception:
            return None

    def delete_secret(self, name: str) -> bool:
        key = self._validate_name(name)
        data = self._read_all()
        if key not in data:
            return False
        del data[key]
        self._write_all(data)
        return True

    def list_keys(self) -> list[str]:
        return sorted(self._read_all().keys())


default_secret_store = DPAPISecretStore()


def get_secret_or_env(secret_name: str, env_var: str) -> Optional[str]:
    """Read secret from environment variable first, then optional encrypted DPAPI store."""
    env_val = os.environ.get(env_var)
    if env_val:
        return env_val
    return default_secret_store.get_secret(secret_name)


def get_gemini_api_key(env_var: str = "GEMINI_API_KEY") -> Optional[str]:
    """Read API key from environment first, then optional encrypted DPAPI store."""
    return get_secret_or_env("gemini_api_key", env_var)
