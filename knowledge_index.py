"""JARVIS EVOLVE — Phase E: Incremental SQLite FTS5 Knowledge Index.

Uses a dedicated lightweight SQLite database (`second_brain_index.db`) so it
never duplicates or risks corrupting `jarvis_memory.db`.
Original user files are strictly read-only — never modified or deleted.
"""

from __future__ import annotations

import datetime
import sqlite3
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from document_parser import parse_document
from vault_resolver import VaultResolver

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_INDEX_DB = BASE_DIR / "second_brain_index.db"


@dataclass
class IndexReport:
    indexed: int = 0
    updated: int = 0
    unchanged: int = 0
    removed_stale: int = 0
    skipped_unsupported: int = 0
    skipped_sensitive: int = 0
    warnings: list[str] = None  # type: ignore[assignment]

    def __post_init__(self):
        if self.warnings is None:
            self.warnings = []


class KnowledgeIndex:
    """Thread-safe incremental SQLite + FTS5 index for local documents."""

    def __init__(self, db_path: Path | str = DEFAULT_INDEX_DB):
        self.db_path = Path(db_path)
        self._lock = threading.RLock()
        self._init_db()

    @contextmanager
    def _connect(self):
        conn = sqlite3.connect(str(self.db_path), timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._lock:
            try:
                with self._connect() as conn:
                    conn.execute(
                        """
                        CREATE TABLE IF NOT EXISTS knowledge_documents (
                            id INTEGER PRIMARY KEY AUTOINCREMENT,
                            relative_path TEXT UNIQUE NOT NULL,
                            filename TEXT NOT NULL,
                            file_type TEXT NOT NULL,
                            content_hash TEXT NOT NULL,
                            modified_at REAL NOT NULL,
                            indexed_at TEXT NOT NULL,
                            extraction_status TEXT NOT NULL
                        )
                        """
                    )
                    conn.execute(
                        """
                        CREATE TABLE IF NOT EXISTS knowledge_chunks (
                            id INTEGER PRIMARY KEY AUTOINCREMENT,
                            document_id INTEGER NOT NULL REFERENCES knowledge_documents(id) ON DELETE CASCADE,
                            chunk_index INTEGER NOT NULL,
                            heading TEXT NOT NULL,
                            page_number INTEGER,
                            content TEXT NOT NULL,
                            content_hash TEXT NOT NULL
                        )
                        """
                    )
                    conn.execute(
                        """
                        CREATE TABLE IF NOT EXISTS knowledge_tags (
                            document_id INTEGER NOT NULL REFERENCES knowledge_documents(id) ON DELETE CASCADE,
                            tag TEXT NOT NULL,
                            PRIMARY KEY (document_id, tag)
                        )
                        """
                    )
                    conn.execute(
                        """
                        CREATE VIRTUAL TABLE IF NOT EXISTS knowledge_chunks_fts USING fts5(
                            chunk_id UNINDEXED,
                            filename,
                            heading,
                            content,
                            tokenize='porter unicode61'
                        )
                        """
                    )
                    conn.commit()
            except sqlite3.DatabaseError:
                # Corrupt index DB: quarantine it aside rather than crashing JARVIS
                corrupt = self.db_path.with_suffix(f".corrupt_{int(datetime.datetime.now().timestamp())}.db")
                try:
                    if self.db_path.exists():
                        self.db_path.rename(corrupt)
                except OSError:
                    pass
                with self._connect() as conn:
                    conn.execute(
                        """
                        CREATE TABLE IF NOT EXISTS knowledge_documents (
                            id INTEGER PRIMARY KEY AUTOINCREMENT,
                            relative_path TEXT UNIQUE NOT NULL,
                            filename TEXT NOT NULL,
                            file_type TEXT NOT NULL,
                            content_hash TEXT NOT NULL,
                            modified_at REAL NOT NULL,
                            indexed_at TEXT NOT NULL,
                            extraction_status TEXT NOT NULL
                        )
                        """
                    )
                    conn.execute(
                        """
                        CREATE TABLE IF NOT EXISTS knowledge_chunks (
                            id INTEGER PRIMARY KEY AUTOINCREMENT,
                            document_id INTEGER NOT NULL REFERENCES knowledge_documents(id) ON DELETE CASCADE,
                            chunk_index INTEGER NOT NULL,
                            heading TEXT NOT NULL,
                            page_number INTEGER,
                            content TEXT NOT NULL,
                            content_hash TEXT NOT NULL
                        )
                        """
                    )
                    conn.execute(
                        """
                        CREATE TABLE IF NOT EXISTS knowledge_tags (
                            document_id INTEGER NOT NULL REFERENCES knowledge_documents(id) ON DELETE CASCADE,
                            tag TEXT NOT NULL,
                            PRIMARY KEY (document_id, tag)
                        )
                        """
                    )
                    conn.execute(
                        """
                        CREATE VIRTUAL TABLE IF NOT EXISTS knowledge_chunks_fts USING fts5(
                            chunk_id UNINDEXED,
                            filename,
                            heading,
                            content,
                            tokenize='porter unicode61'
                        )
                        """
                    )
                    conn.commit()

    def index_vault(self, resolver: VaultResolver) -> IndexReport:
        """Incrementally index all files from approved roots in `resolver`."""
        report = IndexReport()
        scan = resolver.scan()
        report.skipped_unsupported = scan.skipped_unsupported
        report.skipped_sensitive = scan.skipped_sensitive
        report.warnings.extend(scan.errors)

        now = datetime.datetime.now().isoformat(timespec="seconds")
        seen_paths: set[str] = set()

        with self._lock, self._connect() as conn:
            existing_rows = {
                row["relative_path"]: (row["id"], row["content_hash"])
                for row in conn.execute("SELECT id, relative_path, content_hash FROM knowledge_documents")
            }

            for root, fpath, rel_path in scan.files:
                seen_paths.add(rel_path)
                try:
                    mtime = fpath.stat().st_mtime
                    parsed = parse_document(fpath)
                except Exception as exc:
                    report.warnings.append(f"{rel_path}: {exc}")
                    continue

                if parsed.warning:
                    report.warnings.append(f"{rel_path}: {parsed.warning}")

                prev = existing_rows.get(rel_path)
                if prev is not None and prev[1] == parsed.content_hash and parsed.content_hash:
                    report.unchanged += 1
                    continue

                with conn:
                    if prev is not None:
                        doc_id = prev[0]
                        conn.execute(
                            "DELETE FROM knowledge_chunks_fts WHERE chunk_id IN (SELECT id FROM knowledge_chunks WHERE document_id = ?)",
                            (doc_id,),
                        )
                        conn.execute("DELETE FROM knowledge_chunks WHERE document_id = ?", (doc_id,))
                        conn.execute("DELETE FROM knowledge_tags WHERE document_id = ?", (doc_id,))
                        conn.execute(
                            """
                            UPDATE knowledge_documents
                            SET filename=?, file_type=?, content_hash=?, modified_at=?, indexed_at=?, extraction_status=?
                            WHERE id=?
                            """,
                            (parsed.filename, parsed.file_type, parsed.content_hash, mtime, now, parsed.status, doc_id),
                        )
                        report.updated += 1
                    else:
                        cur = conn.execute(
                            """
                            INSERT INTO knowledge_documents
                            (relative_path, filename, file_type, content_hash, modified_at, indexed_at, extraction_status)
                            VALUES (?, ?, ?, ?, ?, ?, ?)
                            """,
                            (rel_path, parsed.filename, parsed.file_type, parsed.content_hash, mtime, now, parsed.status),
                        )
                        doc_id = cur.lastrowid
                        report.indexed += 1

                    for tag in parsed.tags:
                        conn.execute(
                            "INSERT OR IGNORE INTO knowledge_tags (document_id, tag) VALUES (?, ?)",
                            (doc_id, tag),
                        )

                    for ch in parsed.chunks:
                        c_cur = conn.execute(
                            """
                            INSERT INTO knowledge_chunks
                            (document_id, chunk_index, heading, page_number, content, content_hash)
                            VALUES (?, ?, ?, ?, ?, ?)
                            """,
                            (doc_id, ch.chunk_index, ch.heading, ch.page_number, ch.content, ch.content_hash),
                        )
                        cid = c_cur.lastrowid
                        conn.execute(
                            "INSERT INTO knowledge_chunks_fts (chunk_id, filename, heading, content) VALUES (?, ?, ?, ?)",
                            (cid, parsed.filename, ch.heading, ch.content),
                        )

            # Never prune stale records if any configured root is temporarily unavailable
            if scan.unavailable_roots:
                report.warnings.append(
                    f"Preserved existing index: skipped stale-record pruning because "
                    f"{len(scan.unavailable_roots)} configured root(s) are temporarily unavailable."
                )
            else:
                stale_paths = [p for p in existing_rows.keys() if p not in seen_paths]
                if stale_paths:
                    with conn:
                        for sp in stale_paths:
                            doc_id = existing_rows[sp][0]
                            conn.execute(
                                "DELETE FROM knowledge_chunks_fts WHERE chunk_id IN (SELECT id FROM knowledge_chunks WHERE document_id = ?)",
                                (doc_id,),
                            )
                            conn.execute("DELETE FROM knowledge_documents WHERE id = ?", (doc_id,))
                            report.removed_stale += 1

        return report

    def stats(self) -> dict[str, int]:
        with self._lock, self._connect() as conn:
            docs = conn.execute("SELECT COUNT(*) FROM knowledge_documents").fetchone()[0]
            chunks = conn.execute("SELECT COUNT(*) FROM knowledge_chunks").fetchone()[0]
            tags = conn.execute("SELECT COUNT(DISTINCT tag) FROM knowledge_tags").fetchone()[0]
            return {"documents": docs, "chunks": chunks, "tags": tags}
