"""Persistent SQLite Memory for Hinglish JARVIS (zero extra dependencies).

Stores:
  - facts: long-term key/value facts about the user (name, college, preferences, exams)
  - reminders: scheduled reminders with due timestamps (survive restarts)
  - notes: personal voice notes (auto-imports existing jarvis_notes.txt once)
"""

from contextlib import contextmanager
import datetime
import sqlite3
import threading
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "jarvis_memory.db"
LEGACY_NOTES_FILE = BASE_DIR / "jarvis_notes.txt"


class JarvisMemory:
    def __init__(self, db_path: Path = DB_PATH):
        self.db_path = Path(db_path)
        self._lock = threading.Lock()
        self._init_db()

    @contextmanager
    def _connect(self):
        conn = sqlite3.connect(str(self.db_path), timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
        finally:
            conn.close()

    def _init_db(self):
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS facts (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS reminders (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    message TEXT NOT NULL,
                    due_at TEXT NOT NULL,
                    done INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS notes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS research_cache (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    query TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    sources_json TEXT NOT NULL,
                    confidence TEXT NOT NULL,
                    verified INTEGER NOT NULL DEFAULT 0,
                    checked_at TEXT NOT NULL
                )
                """
            )
            conn.commit()
        self._import_legacy_notes_once()

    def _import_legacy_notes_once(self):
        if not LEGACY_NOTES_FILE.exists():
            return
        with self._lock, self._connect() as conn:
            count = conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0]
            if count > 0:
                return
            raw_lines = LEGACY_NOTES_FILE.read_text(encoding="utf-8").splitlines()
            now = datetime.datetime.now().isoformat(timespec="seconds")
            for line in raw_lines:
                clean = line.strip()
                if clean:
                    conn.execute(
                        "INSERT INTO notes (content, created_at) VALUES (?, ?)",
                        (clean, now),
                    )
            conn.commit()

    # ---------- Facts ----------

    def remember_fact(self, key: str, value: str) -> str:
        norm_key = key.strip().lower()
        clean_val = value.strip()
        if not norm_key or not clean_val:
            return "Both key and value are required."
        now = datetime.datetime.now().isoformat(timespec="seconds")
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO facts (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at
                """,
                (norm_key, clean_val, now),
            )
            conn.commit()
        return f"Remembered: {norm_key} = {clean_val}"

    def recall_fact(self, query: str) -> str:
        import re

        stopwords = {
            "a", "an", "the", "in", "on", "at", "to", "of", "is", "am", "are", "was",
            "were", "be", "do", "does", "did", "for", "my", "me", "i", "we", "you",
            "what", "which", "where", "when", "who", "how", "about", "that", "this",
            "ka", "ki", "ke", "ko", "se", "mein", "par", "hai", "ho", "mera", "meri",
            "mere", "kya", "bata", "batao",
        }
        q = query.strip().lower()
        if not q:
            return self.list_memories()
        with self._lock, self._connect() as conn:
            exact = conn.execute(
                "SELECT key, value FROM facts WHERE key = ?", (q,)
            ).fetchone()
            if exact:
                return f"{exact['key']}: {exact['value']}"
            all_rows = conn.execute(
                "SELECT key, value, updated_at FROM facts ORDER BY updated_at DESC"
            ).fetchall()

        norm_q = " ".join(re.sub(r"[^a-z0-9_]+", " ", q).replace("_", " ").split())
        raw_tokens = [t for t in norm_q.split() if len(t) >= 2]
        filtered = [t for t in raw_tokens if t not in stopwords]
        tokens = filtered if filtered else raw_tokens
        scored: list[tuple[int, str, str]] = []
        for r in all_rows:
            k_low = r["key"].lower()
            v_low = r["value"].lower()
            k_words = set(re.sub(r"[^a-z0-9]+", " ", k_low.replace("_", " ")).split())
            v_words = set(re.sub(r"[^a-z0-9]+", " ", v_low.replace("_", " ")).split())
            score = 0
            if len(q) >= 3 and q in k_low:
                score += 6
            if len(q) >= 3 and q in v_low:
                score += 4
            for tok in tokens:
                if tok in k_words:
                    score += 4
                elif len(tok) >= 4 and tok in k_low:
                    score += 2
                if tok in v_words:
                    score += 2
                elif len(tok) >= 4 and tok in v_low:
                    score += 1
            if score > 0:
                scored.append((score, r["key"], r["value"]))

        scored.sort(key=lambda item: item[0], reverse=True)
        if not scored:
            return f"No memory found matching '{query}'."
        top = scored[:8]
        return "Matching memories: " + "; ".join(f"{k} = {v}" for _, k, v in top)

    def forget_fact(self, key: str) -> str:
        norm_key = key.strip().lower()
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM facts WHERE key = ?", (norm_key,))
            conn.commit()
        if cur.rowcount == 0:
            return f"No memory found with key '{norm_key}'."
        return f"Forgot '{norm_key}'."

    def list_memories(self) -> str:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT key, value FROM facts ORDER BY updated_at DESC LIMIT 20"
            ).fetchall()
        if not rows:
            return "No saved memories yet."
        return "Saved memories: " + "; ".join(f"{r['key']} = {r['value']}" for r in rows)

    # ---------- Notes ----------

    def add_note(self, content: str) -> str:
        clean = content.strip()
        if not clean:
            return "Note text was empty."
        now = datetime.datetime.now().isoformat(timespec="seconds")
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO notes (content, created_at) VALUES (?, ?)",
                (clean, now),
            )
            conn.commit()
        return f"Saved note: '{clean}'."

    def list_notes(self, limit: int = 8) -> str:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT content, created_at FROM notes ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        if not rows:
            return "No notes saved yet."
        return "Recent notes:\n" + "\n".join(
            f"[{r['created_at'][:16].replace('T', ' ')}] {r['content']}"
            for r in reversed(rows)
        )

    # ---------- Reminders ----------

    def add_reminder(self, minutes: float, message: str) -> str:
        clean = message.strip()
        if not clean:
            return "Reminder message cannot be empty."
        if minutes <= 0 or minutes > 10080:
            return "Minutes must be between 0.1 and 10080 (7 days)."
        now = datetime.datetime.now()
        due = now + datetime.timedelta(minutes=float(minutes))
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO reminders (message, due_at, done, created_at) VALUES (?, ?, 0, ?)",
                (clean, due.isoformat(timespec="seconds"), now.isoformat(timespec="seconds")),
            )
            conn.commit()
        return f"Reminder set for {due.strftime('%I:%M %p')}: '{clean}'."

    def list_reminders(self) -> str:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT id, message, due_at FROM reminders WHERE done = 0 ORDER BY due_at ASC LIMIT 10"
            ).fetchall()
        if not rows:
            return "No active reminders."
        parts = []
        for r in rows:
            due = datetime.datetime.fromisoformat(r["due_at"]).strftime("%d %b %I:%M %p")
            parts.append(f"#{r['id']} ({due}): {r['message']}")
        return "Active reminders: " + " | ".join(parts)

    def pop_due_reminders(self) -> list[str]:
        """Atomically returns & marks done all reminders whose due_at <= now."""
        now_iso = datetime.datetime.now().isoformat(timespec="seconds")
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT id, message FROM reminders WHERE done = 0 AND due_at <= ? ORDER BY due_at ASC",
                (now_iso,),
            ).fetchall()
            if not rows:
                return []
            ids = [(r["id"],) for r in rows]
            conn.executemany("UPDATE reminders SET done = 1 WHERE id = ?", ids)
            conn.commit()
            return [r["message"] for r in rows]

    # ---------- Verified Research Findings ----------

    def save_research_finding(
        self,
        query: str,
        summary: str,
        sources_json: str,
        confidence: str,
        verified: bool,
    ) -> bool:
        """Stores research metadata in research_cache — never promotes unverified claims to facts."""
        if not verified:
            return False
        now = datetime.datetime.now().isoformat(timespec="seconds")
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO research_cache (query, summary, sources_json, confidence, verified, checked_at)
                VALUES (?, ?, ?, ?, 1, ?)
                """,
                (query.strip(), summary.strip(), sources_json, confidence, now),
            )
            conn.commit()
        return True

    def get_recent_research(self, query: str, limit: int = 3) -> list[dict]:
        q = query.strip().lower()
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT query, summary, sources_json, confidence, checked_at
                FROM research_cache
                WHERE verified = 1 AND LOWER(query) LIKE ?
                ORDER BY id DESC LIMIT ?
                """,
                (f"%{q}%", limit),
            ).fetchall()
        return [dict(r) for r in rows]

    # ---------- System Prompt Context ----------

    def build_context_summary(self) -> str:
        sections = []
        pref_keys = ("pref_language", "pref_depth", "response_style")
        placeholders = ",".join("?" for _ in pref_keys)
        with self._lock, self._connect() as conn:
            prefs = conn.execute(
                f"SELECT key, value FROM facts WHERE LOWER(key) IN ({placeholders}) ORDER BY updated_at DESC",
                pref_keys,
            ).fetchall()
            general = conn.execute(
                f"SELECT key, value FROM facts WHERE LOWER(key) NOT IN ({placeholders}) ORDER BY updated_at DESC LIMIT 15",
                pref_keys,
            ).fetchall()
            reminders = conn.execute(
                "SELECT message, due_at FROM reminders WHERE done = 0 ORDER BY due_at ASC LIMIT 5"
            ).fetchall()
        if prefs:
            sections.append("User preferences: " + "; ".join(f"{r['key']}={r['value']}" for r in prefs))
        if general:
            sections.append("Long-term user memory: " + "; ".join(f"{r['key']}={r['value']}" for r in general))
        if reminders:
            sections.append(
                "Pending reminders: "
                + "; ".join(f"{r['message']} (due {r['due_at'][:16].replace('T', ' ')})" for r in reminders)
            )
        return "\n".join(sections)


# Singleton default instance used by tools.py & bot.py
default_memory = JarvisMemory()
