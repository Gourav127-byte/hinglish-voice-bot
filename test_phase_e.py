"""Automated tests for JARVIS EVOLVE Phase E: Second Brain."""

import tempfile
import unittest
from pathlib import Path

import bot
from document_parser import parse_document, parse_html, parse_markdown
from knowledge_index import KnowledgeIndex
from safety_gate import SafetyDecision, evaluate_tool_action
from second_brain import SecondBrain, UNTRUSTED_NOTE_NOTICE
from vault_resolver import VaultResolver, validate_vault_root


class TestVaultResolverAndParsers(unittest.TestCase):
    def test_refuses_drive_root_and_sensitive_folders(self):
        ok_drive, _, _ = validate_vault_root("C:\\")
        self.assertFalse(ok_drive)
        ok_ssh, _, _ = validate_vault_root(r"C:\Users\helen\.ssh")
        self.assertFalse(ok_ssh)

    def test_scans_supported_and_skips_hidden_and_unsupported(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "vault"
            root.mkdir()
            (root / "notes.md").write_text("# Intro\nHello world", encoding="utf-8")
            (root / ".env").write_text("SECRET=1", encoding="utf-8")
            (root / "blob.bin").write_bytes(b"\x00\x01")
            obs = root / ".obsidian"
            obs.mkdir()
            (obs / "workspace.json").write_text("{}", encoding="utf-8")

            resolver = VaultResolver(roots=[root])
            scan = resolver.scan()
            rels = [r[2] for r in scan.files]
            self.assertEqual(rels, ["notes.md"])
            self.assertEqual(scan.skipped_unsupported, 1)
            self.assertGreaterEqual(scan.skipped_sensitive, 1)

    def test_markdown_and_html_parsing(self):
        with tempfile.TemporaryDirectory() as tmp:
            md_path = Path(tmp) / "ml.md"
            md_path.write_text(
                "---\ntags: [ml, exam]\n---\n"
                "# Gradient Descent\n"
                "Updates weights using learning rate. See [[Backpropagation]] #optimization\n"
                "```python\n# not a heading\nx = 1\n```\n",
                encoding="utf-8",
            )
            doc = parse_markdown(md_path)
            self.assertEqual(doc.status, "ok")
            self.assertIn("ml", doc.tags)
            self.assertIn("exam", doc.tags)
            self.assertIn("optimization", doc.tags)
            self.assertEqual(doc.wiki_links, ["Backpropagation"])
            self.assertEqual(len(doc.chunks), 1)
            self.assertEqual(doc.chunks[0].heading, "Gradient Descent")

            html_path = Path(tmp) / "page.html"
            html_path.write_text(
                "<html><head><title>Crypto Guide</title><script>evil()</script></head>"
                "<body><p>AES uses symmetric keys.</p></body></html>",
                encoding="utf-8",
            )
            hdoc = parse_html(html_path)
            self.assertEqual(hdoc.chunks[0].heading, "Crypto Guide")
            self.assertIn("AES uses symmetric keys", hdoc.chunks[0].content)
            self.assertNotIn("evil()", hdoc.chunks[0].content)

    def test_docx_parsing_paragraphs_and_tables(self):
        import docx
        with tempfile.TemporaryDirectory() as tmp:
            dpath = Path(tmp) / "syllabus.docx"
            d = docx.Document()
            d.add_heading("Network Security", level=1)
            d.add_paragraph("TLS encrypts transport traffic.")
            table = d.add_table(rows=1, cols=2)
            table.rows[0].cells[0].text = "DES"
            table.rows[0].cells[1].text = "56-bit key"
            d.save(str(dpath))

            parsed = parse_document(dpath)
            self.assertEqual(parsed.status, "ok")
            joined = "\n".join(c.content for c in parsed.chunks)
            self.assertIn("TLS encrypts transport traffic.", joined)
            self.assertIn("DES | 56-bit key", joined)


class TestSecondBrainIndexAndRetrieval(unittest.TestCase):
    def test_incremental_index_search_citations_and_stale_cleanup(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "vault"
            root.mkdir()
            db_path = Path(tmp) / "index.db"

            ml_file = root / "MachineLearning.md"
            ml_file.write_text(
                "# Gradient Descent\n"
                "Gradient descent minimizes the loss function step by step. #ml\n",
                encoding="utf-8",
            )
            os_file = root / "OperatingSystems.txt"
            os_file.write_text("Deadlock requires mutual exclusion and circular wait.", encoding="utf-8")

            resolver = VaultResolver(roots=[root])
            idx = KnowledgeIndex(db_path=db_path)
            brain = SecondBrain(resolver=resolver, index=idx)

            r1 = brain.reindex()
            self.assertEqual(r1.indexed, 2)
            self.assertEqual(r1.updated, 0)

            # Second run with no changes -> unchanged
            r2 = brain.reindex()
            self.assertEqual(r2.indexed, 0)
            self.assertEqual(r2.unchanged, 2)

            # Search with tag filter and verify exact citation + untrusted framing
            resp = brain.format_search_response("gradient descent loss", tag="ml")
            self.assertIn(UNTRUSTED_NOTE_NOTICE, resp)
            self.assertIn("MachineLearning.md", resp)
            self.assertIn("Gradient Descent", resp)

            # Multi-note summary context
            summary_ctx = brain.format_summary_context("deadlock")
            self.assertIn("OperatingSystems.txt", summary_ctx)

            # Missing topic must say honestly not found
            missing = brain.format_search_response("quantum teleportation recipes")
            self.assertIn("No matching notes", missing)

            # Modify file -> updated
            ml_file.write_text(
                "# Gradient Descent\nUpdated explanation with momentum and Adam optimizer. #ml\n",
                encoding="utf-8",
            )
            r3 = brain.reindex()
            self.assertEqual(r3.updated, 1)
            self.assertIn("Adam optimizer", brain.format_search_response("Adam optimizer"))

            # Delete file -> stale entry pruned from index
            os_file.unlink()
            r4 = brain.reindex()
            self.assertEqual(r4.removed_stale, 1)
            self.assertIn("No matching notes", brain.format_search_response("circular wait"))

    def test_corrupt_index_recovers_gracefully(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "corrupt_index.db"
            db_path.write_bytes(b"NOT A SQLITE DATABASE FILE")
            idx = KnowledgeIndex(db_path=db_path)
            self.assertEqual(idx.stats()["documents"], 0)

    def test_tools_wired_and_safe(self):
        names = [d.name for d in bot.ALL_TOOL_DECLARATIONS]
        self.assertGreaterEqual(len(names), 22)
        for req in ("search_second_brain", "summarize_knowledge", "index_second_brain"):
            self.assertIn(req, names)
        for name in ("search_second_brain", "summarize_knowledge", "index_second_brain"):
            v = evaluate_tool_action(name, {})
            self.assertEqual(v.decision, SafetyDecision.SAFE)


if __name__ == "__main__":
    unittest.main(verbosity=2)
