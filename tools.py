"""Safe, modular Windows desktop tools for Hinglish JARVIS (Gemini 3.8 Live).

All tools use `behavior="NON_BLOCKING"` so Gemini can speak natural
confirmations while actions run asynchronously. No arbitrary destructive
shell execution is exposed.
"""

import ctypes
import datetime
import json
import os
import shutil
import subprocess
import webbrowser
from pathlib import Path
from urllib.parse import quote_plus

from google.genai import types

from memory import default_memory

BASE_DIR = Path(__file__).resolve().parent
PROJECTS_DIR = Path(r"C:\Users\helen\.gemini\antigravity\scratch")

# Safe allowlist of common Windows apps
APP_MAP = {
    "chrome": "chrome",
    "google chrome": "chrome",
    "brave": "brave",
    "brave browser": "brave",
    "edge": "msedge",
    "microsoft edge": "msedge",
    "vscode": "code",
    "vs code": "code",
    "code": "code",
    "notepad": "notepad",
    "calculator": "calc",
    "calc": "calc",
    "explorer": "explorer",
    "file explorer": "explorer",
    "files": "explorer",
    "terminal": "wt",
    "cmd": "cmd",
    "powershell": "powershell",
    "settings": "ms-settings:",
    "task manager": "taskmgr",
    "paint": "mspaint",
    "spotify": "spotify:",
    "discord": "discord:",
}

WEBSITE_MAP = {
    "youtube": "https://www.youtube.com",
    "google": "https://www.google.com",
    "github": "https://github.com",
    "gmail": "https://mail.google.com",
    "linkedin": "https://www.linkedin.com",
    "leetcode": "https://leetcode.com",
    "chatgpt": "https://chatgpt.com",
    "whatsapp": "https://web.whatsapp.com",
    "instagram": "https://www.instagram.com",
    "colab": "https://colab.research.google.com",
}

# Windows Virtual Key codes for media/volume control
VK_MEDIA = {
    "play_pause": 0xB3,
    "next": 0xB0,
    "previous": 0xB1,
    "volume_up": 0xAF,
    "volume_down": 0xAE,
    "mute": 0xAD,
}


def _press_vk(vk_code: int, times: int = 1):
    user32 = ctypes.windll.user32
    KEYEVENTF_KEYUP = 0x0002
    for _ in range(times):
        user32.keybd_event(vk_code, 0, 0, 0)
        user32.keybd_event(vk_code, 0, KEYEVENTF_KEYUP, 0)


# ---------- Tool Implementations ----------

def open_app(app_name: str) -> str:
    key = app_name.strip().lower()
    target = APP_MAP.get(key)
    if not target:
        return f"App '{app_name}' is not in the safe allowlist. Supported: {', '.join(sorted(set(APP_MAP.keys())))}."
    try:
        if target.endswith(":"):
            os.startfile(target)
        else:
            subprocess.Popen(target, shell=False)
        return f"Opened {app_name}."
    except FileNotFoundError:
        try:
            os.startfile(target)
            return f"Opened {app_name}."
        except Exception as e:
            return f"Could not open {app_name}: {e}"
    except Exception as e:
        return f"Could not open {app_name}: {e}"


BROWSER_EXE_MAP = {
    "brave": "brave",
    "brave browser": "brave",
    "chrome": "chrome",
    "google chrome": "chrome",
    "edge": "msedge",
    "microsoft edge": "msedge",
}


def open_website(url_or_name: str, browser: str = "") -> str:
    raw = url_or_name.strip()
    lower = raw.lower()
    if lower in WEBSITE_MAP:
        url = WEBSITE_MAP[lower]
    elif lower.startswith(("http://", "https://")):
        url = raw
    elif "." in raw and " " not in raw:
        url = f"https://{raw}"
    else:
        return f"Unknown website '{raw}'. Try a full domain like example.com or a common site name."

    b_key = (browser or "").strip().lower()
    if b_key:
        exe = BROWSER_EXE_MAP.get(b_key)
        if not exe:
            return f"Unsupported browser '{browser}'. Choose: brave, chrome, edge."
        try:
            subprocess.Popen([exe, url], shell=False)
            return f"Opened {url} in {browser}."
        except FileNotFoundError:
            pass
        except Exception as e:
            return f"Could not open {url} in {browser}: {e}"

    opened = webbrowser.open(url)
    if not opened:
        return f"Could not open {url} in the default browser."
    return f"Opened {url} in the browser."


def search_google(query: str) -> str:
    q = query.strip()
    if not q:
        return "Empty search query."
    url = f"https://www.google.com/search?q={quote_plus(q)}"
    webbrowser.open(url)
    return f"Searching Google for '{q}'."


def search_youtube(query: str) -> str:
    q = query.strip()
    if not q:
        return "Empty YouTube query."
    url = f"https://www.youtube.com/results?search_query={quote_plus(q)}"
    webbrowser.open(url)
    return f"Opened YouTube search for '{q}'."


def media_control(action: str) -> str:
    act = action.strip().lower().replace(" ", "_").replace("-", "_")
    vk = VK_MEDIA.get(act)
    if vk is None:
        return f"Unsupported media action '{action}'. Use: play_pause, next, previous, volume_up, volume_down, mute."
    repeats = 4 if act in ("volume_up", "volume_down") else 1
    _press_vk(vk, times=repeats)
    return f"Executed media action: {act}."


def get_system_status() -> str:
    now = datetime.datetime.now().strftime("%A, %d %B %Y, %I:%M %p")
    total, used, free = shutil.disk_usage("C:\\")
    disk_free_gb = round(free / (1024 ** 3), 1)
    disk_total_gb = round(total / (1024 ** 3), 1)

    ps_cmd = (
        "$os = Get-CimInstance Win32_OperatingSystem; "
        "$ramFree = [math]::Round($os.FreePhysicalMemory/1MB, 1); "
        "$ramTotal = [math]::Round($os.TotalVisibleMemorySize/1MB, 1); "
        "$cpu = (Get-CimInstance Win32_Processor | Measure-Object LoadPercentage -Average).Average; "
        "$bat = Get-CimInstance Win32_Battery -ErrorAction SilentlyContinue; "
        "$batTxt = if ($bat) { \"$($bat.EstimatedChargeRemaining)%\" } else { 'Desktop/AC' }; "
        "@{cpu=$cpu; ram_free=$ramFree; ram_total=$ramTotal; battery=$batTxt} | ConvertTo-Json -Compress"
    )
    extra = ""
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_cmd],
            capture_output=True, text=True, timeout=6
        )
        if res.returncode == 0 and res.stdout.strip():
            data = json.loads(res.stdout.strip())
            parts = []
            if data.get("cpu") is not None:
                parts.append(f"CPU: {data['cpu']}%")
            if data.get("ram_total"):
                parts.append(f"RAM free: {data['ram_free']}/{data['ram_total']} GB")
            if data.get("battery") and data["battery"] != "Desktop/AC":
                parts.append(f"Battery: {data['battery']}")
            if parts:
                extra = " " + ", ".join(parts) + "."
    except Exception:
        pass

    return f"Time: {now}. Disk C: {disk_free_gb} GB free of {disk_total_gb} GB.{extra}"


def take_note(text: str) -> str:
    return default_memory.add_note(text)


def read_notes() -> str:
    return default_memory.list_notes(limit=8)


def remember_fact(key: str, value: str) -> str:
    return default_memory.remember_fact(key, value)


def recall_fact(query: str) -> str:
    return default_memory.recall_fact(query)


def forget_fact(key: str) -> str:
    return default_memory.forget_fact(key)


def list_memories() -> str:
    return default_memory.list_memories()


def add_reminder(minutes: float, message: str) -> str:
    return default_memory.add_reminder(minutes, message)


def list_reminders() -> str:
    return default_memory.list_reminders()


def list_projects() -> str:
    if not PROJECTS_DIR.exists():
        return f"Projects directory not found: {PROJECTS_DIR}"
    dirs = sorted(p.name for p in PROJECTS_DIR.iterdir() if p.is_dir())
    if not dirs:
        return "No projects found."
    return "Projects: " + ", ".join(dirs)


def open_project(name: str, editor: str = "explorer") -> str:
    target = PROJECTS_DIR / name.strip()
    if not target.exists():
        # Try case-insensitive partial match
        matches = [p for p in PROJECTS_DIR.iterdir() if p.is_dir() and name.strip().lower() in p.name.lower()]
        if not matches:
            return f"Project '{name}' not found in {PROJECTS_DIR}."
        target = matches[0]
    if editor.lower() in ("code", "vscode", "vs code"):
        try:
            subprocess.Popen(["code", str(target)], shell=False)
            return f"Opened project {target.name} in VS Code."
        except Exception:
            os.startfile(str(target))
            return f"VS Code not found on PATH; opened {target.name} in File Explorer."
    os.startfile(str(target))
    return f"Opened project folder {target.name}."


# Safe allowlist for graceful (non-forced) app closing.
# Deliberately excludes explorer.exe, cmd, powershell, and system processes.
CLOSE_APP_MAP = {
    "notepad": "notepad.exe",
    "calculator": "CalculatorApp.exe",
    "calc": "CalculatorApp.exe",
    "paint": "mspaint.exe",
    "mspaint": "mspaint.exe",
    "chrome": "chrome.exe",
    "google chrome": "chrome.exe",
    "brave": "brave.exe",
    "brave browser": "brave.exe",
    "edge": "msedge.exe",
    "microsoft edge": "msedge.exe",
    "spotify": "Spotify.exe",
    "discord": "Discord.exe",
    "vscode": "Code.exe",
    "vs code": "Code.exe",
}


def close_app(app_name: str) -> str:
    key = (app_name or "").strip().lower()
    exe = CLOSE_APP_MAP.get(key)
    if not exe:
        return (
            f"Cannot safely close '{app_name}'. Only allowlisted apps can be closed gracefully: "
            f"{', '.join(sorted(set(CLOSE_APP_MAP.keys())))}."
        )
    try:
        # Graceful WM_CLOSE (no /F force kill) so unsaved work prompts safely.
        res = subprocess.run(
            ["taskkill", "/IM", exe],
            capture_output=True,
            text=True,
            timeout=5,
            shell=False,
        )
        if res.returncode == 0:
            return f"Sent graceful close signal to {app_name}."
        err_out = (res.stderr or res.stdout or "").strip()
        if "not found" in err_out.lower():
            return f"{app_name} is not currently running."
        return f"Could not close {app_name}: {err_out or 'unknown error'}"
    except Exception as e:
        return f"Could not close {app_name}: {e}"


def lock_laptop() -> str:
    try:
        ctypes.windll.user32.LockWorkStation()
        return "Laptop locked."
    except Exception as e:
        return f"Could not lock laptop: {e}"


# ---------- Tool Registry & Declarations ----------

TOOL_FUNCTIONS = {
    "open_app": open_app,
    "close_app": close_app,
    "open_website": open_website,
    "search_google": search_google,
    "search_youtube": search_youtube,
    "media_control": media_control,
    "get_system_status": get_system_status,
    "take_note": take_note,
    "read_notes": read_notes,
    "remember_fact": remember_fact,
    "recall_fact": recall_fact,
    "forget_fact": forget_fact,
    "list_memories": list_memories,
    "add_reminder": add_reminder,
    "list_reminders": list_reminders,
    "list_projects": list_projects,
    "open_project": open_project,
    "lock_laptop": lock_laptop,
}

JARVIS_TOOL_DECLARATIONS = [
    types.FunctionDeclaration(
        name="open_app",
        description="Opens a common Windows desktop app (chrome, brave, edge, vscode, notepad, calculator, explorer, terminal, settings, task manager, paint, spotify, discord).",
        behavior="NON_BLOCKING",
        parameters={
            "type": "OBJECT",
            "properties": {"app_name": {"type": "STRING", "description": "Name of the app to open."}},
            "required": ["app_name"],
        },
    ),
    types.FunctionDeclaration(
        name="close_app",
        description="Gracefully closes a safe allowlisted Windows app (notepad, calculator, paint, chrome, brave, edge, vscode, spotify, discord) without force-killing unsaved work.",
        behavior="NON_BLOCKING",
        parameters={
            "type": "OBJECT",
            "properties": {"app_name": {"type": "STRING", "description": "Name of the allowlisted app to close."}},
            "required": ["app_name"],
        },
    ),
    types.FunctionDeclaration(
        name="open_website",
        description="Opens a website URL or common site name (youtube, google, github, gmail, linkedin, leetcode, whatsapp, colab, etc.) in the default browser or a specific browser (brave, chrome, edge).",
        behavior="NON_BLOCKING",
        parameters={
            "type": "OBJECT",
            "properties": {
                "url_or_name": {"type": "STRING", "description": "Site name or URL."},
                "browser": {"type": "STRING", "description": "Optional specific browser: brave, chrome, or edge."},
            },
            "required": ["url_or_name"],
        },
    ),
    types.FunctionDeclaration(
        name="search_google",
        description="Searches Google in the default browser for the given query.",
        behavior="NON_BLOCKING",
        parameters={
            "type": "OBJECT",
            "properties": {"query": {"type": "STRING"}},
            "required": ["query"],
        },
    ),
    types.FunctionDeclaration(
        name="search_youtube",
        description="Opens YouTube search results for a video, song, or tutorial.",
        behavior="NON_BLOCKING",
        parameters={
            "type": "OBJECT",
            "properties": {"query": {"type": "STRING"}},
            "required": ["query"],
        },
    ),
    types.FunctionDeclaration(
        name="media_control",
        description="Controls laptop media playback and volume: play_pause, next, previous, volume_up, volume_down, mute.",
        behavior="NON_BLOCKING",
        parameters={
            "type": "OBJECT",
            "properties": {
                "action": {
                    "type": "STRING",
                    "description": "One of: play_pause, next, previous, volume_up, volume_down, mute.",
                }
            },
            "required": ["action"],
        },
    ),
    types.FunctionDeclaration(
        name="get_system_status",
        description="Returns current date/time, CPU load, free RAM, free C: disk space, and battery percentage.",
        behavior="NON_BLOCKING",
        parameters={"type": "OBJECT", "properties": {}},
    ),
    types.FunctionDeclaration(
        name="take_note",
        description="Saves a short text note to the user's personal JARVIS notes file.",
        behavior="NON_BLOCKING",
        parameters={
            "type": "OBJECT",
            "properties": {"text": {"type": "STRING"}},
            "required": ["text"],
        },
    ),
    types.FunctionDeclaration(
        name="read_notes",
        description="Reads the user's recent saved JARVIS notes.",
        behavior="NON_BLOCKING",
        parameters={"type": "OBJECT", "properties": {}},
    ),
    types.FunctionDeclaration(
        name="remember_fact",
        description="Stores a long-term fact about the user in persistent SQLite memory (e.g. name, college, exam_date, favorite_language).",
        behavior="NON_BLOCKING",
        parameters={
            "type": "OBJECT",
            "properties": {
                "key": {"type": "STRING", "description": "Short snake_case key (e.g. user_name, next_exam)."},
                "value": {"type": "STRING", "description": "Fact value to remember."},
            },
            "required": ["key", "value"],
        },
    ),
    types.FunctionDeclaration(
        name="recall_fact",
        description="Searches persistent long-term memory for facts matching a key or keyword.",
        behavior="NON_BLOCKING",
        parameters={
            "type": "OBJECT",
            "properties": {"query": {"type": "STRING"}},
            "required": ["query"],
        },
    ),
    types.FunctionDeclaration(
        name="forget_fact",
        description="Deletes a specific saved memory fact by its key.",
        behavior="NON_BLOCKING",
        parameters={
            "type": "OBJECT",
            "properties": {"key": {"type": "STRING"}},
            "required": ["key"],
        },
    ),
    types.FunctionDeclaration(
        name="list_memories",
        description="Lists all saved long-term memory facts about the user.",
        behavior="NON_BLOCKING",
        parameters={"type": "OBJECT", "properties": {}},
    ),
    types.FunctionDeclaration(
        name="add_reminder",
        description="Schedules a persistent reminder that survives restarts and alerts the user after the given number of minutes.",
        behavior="NON_BLOCKING",
        parameters={
            "type": "OBJECT",
            "properties": {
                "minutes": {"type": "NUMBER", "description": "Minutes from now (e.g. 5, 30, 60)."},
                "message": {"type": "STRING", "description": "Reminder message."},
            },
            "required": ["minutes", "message"],
        },
    ),
    types.FunctionDeclaration(
        name="list_reminders",
        description="Lists all active pending reminders.",
        behavior="NON_BLOCKING",
        parameters={"type": "OBJECT", "properties": {}},
    ),
    types.FunctionDeclaration(
        name="list_projects",
        description="Lists the user's coding project folders in the workspace scratch directory.",
        behavior="NON_BLOCKING",
        parameters={"type": "OBJECT", "properties": {}},
    ),
    types.FunctionDeclaration(
        name="open_project",
        description="Opens one of the user's coding project folders in File Explorer or VS Code.",
        behavior="NON_BLOCKING",
        parameters={
            "type": "OBJECT",
            "properties": {
                "name": {"type": "STRING", "description": "Project folder name or partial name."},
                "editor": {"type": "STRING", "description": "Either 'explorer' or 'vscode'."},
            },
            "required": ["name"],
        },
    ),
    types.FunctionDeclaration(
        name="lock_laptop",
        description="Locks the Windows workstation screen immediately.",
        behavior="NON_BLOCKING",
        parameters={"type": "OBJECT", "properties": {}},
    ),
]


def execute_tool(name: str, args: dict) -> str:
    fn = TOOL_FUNCTIONS.get(name)
    if not fn:
        return f"Unknown tool: {name}"
    try:
        return str(fn(**(args or {})))
    except TypeError as e:
        return f"Invalid arguments for {name}: {e}"
    except Exception as e:
        return f"Error running {name}: {e}"
