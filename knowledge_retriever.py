"""JARVIS EVOLVE — Phase E: Hybrid Local Knowledge Retriever.

Ranks results locally using SQLite FTS5 BM25 + exact phrase boost + filename
and heading match boost + optional tag filtering. Zero external API calls.
Every result preserves filename, relative_path, heading, page_number, and excerpt.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

from knowledge_index import KnowledgeIndex

TOKEN_RE = re.compile(r"[A-Za-z0-9]+")


@dataclass
class RetrievedChunk:
    filename: str
    relative_path: str
    heading: str
    page_number: Optional[int]
    excerpt: str
    score: float
    tags: list[str] = field(default_factory=list)

    def format_citation(self) -> str:
        loc = f"under '{self.heading}'" if self.heading else ""
        page = f", page {self.page_number}" if self.page_number is not None else ""
        return f"{self.filename} ({self.relative_path}) {loc}{page}".strip()


def _build_fts_query(raw_query: str) -> str:
    tokens = [t.lower() for t in TOKEN_RE.findall(raw_query or "") if len(t) >= 2]
    if not tokens:
        return ""
    # OR-join sanitized tokens so natural-language questions match flexibly
    return " OR ".join(f'"{t}"' for t in tokens[:10])


class KnowledgeRetriever:
    def __init__(self, index: KnowledgeIndex):
        self.index = index

    def search(
        self,
        query: str,
        *,
        tag: Optional[str] = None,
        limit: int = 5,
    ) -> list[RetrievedChunk]:
        clean_q = (query or "").strip()
        fts_q = _build_fts_query(clean_q)
        norm_tag = (tag or "").strip().lstrip("#").lower() or None

        if not fts_q and not norm_tag:
            return []

        results: list[RetrievedChunk] = []
        with self.index._lock, self.index._connect() as conn:
            if fts_q:
                rows = conn.execute(
                    """
                    SELECT
                        c.id AS chunk_id,
                        d.id AS doc_id,
                        d.filename,
                        d.relative_path,
                        c.heading,
                        c.page_number,
                        c.content,
                        bm25(knowledge_chunks_fts, 0.0, 2.0, 1.5, 1.0) AS rank_score
                    FROM knowledge_chunks_fts
                    JOIN knowledge_chunks c ON c.id = knowledge_chunks_fts.chunk_id
                    JOIN knowledge_documents d ON d.id = c.document_id
                    WHERE knowledge_chunks_fts MATCH ?
                    ORDER BY rank_score ASC
                    LIMIT ?
                    """,
                    (fts_q, max(limit * 4, 20)),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT
                        c.id AS chunk_id,
                        d.id AS doc_id,
                        d.filename,
                        d.relative_path,
                        c.heading,
                        c.page_number,
                        c.content,
                        0.0 AS rank_score
                    FROM knowledge_chunks c
                    JOIN knowledge_documents d ON d.id = c.document_id
                    JOIN knowledge_tags t ON t.document_id = d.id
                    WHERE t.tag = ?
                    LIMIT ?
                    """,
                    (norm_tag, limit),
                ).fetchall()

            phrase_low = clean_q.lower()
            query_tokens = {t.lower() for t in TOKEN_RE.findall(clean_q) if len(t) >= 2}

            for row in rows:
                doc_tags = [
                    r[0] for r in conn.execute(
                        "SELECT tag FROM knowledge_tags WHERE document_id = ? ORDER BY tag",
                        (row["doc_id"],),
                    )
                ]
                if norm_tag and norm_tag not in doc_tags:
                    continue

                content = row["content"]
                content_low = content.lower()
                heading_low = row["heading"].lower()
                filename_low = row["filename"].lower()

                # Higher score = better match
                score = max(0.0, -float(row["rank_score"]))
                if phrase_low and len(phrase_low) >= 4 and phrase_low in content_low:
                    score += 4.0
                if any(tok in heading_low for tok in query_tokens):
                    score += 2.0
                if any(tok in filename_low for tok in query_tokens):
                    score += 1.5
                if norm_tag and norm_tag in doc_tags:
                    score += 1.0

                excerpt = content if len(content) <= 500 else content[:500].rstrip() + "..."
                results.append(
                    RetrievedChunk(
                        filename=row["filename"],
                        relative_path=row["relative_path"],
                        heading=row["heading"],
                        page_number=row["page_number"],
                        excerpt=excerpt,
                        score=round(score, 3),
                        tags=doc_tags,
                    )
                )

        results.sort(key=lambda r: r.score, reverse=True)
        return results[:limit]
