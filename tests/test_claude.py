"""Testes do extrator Claude Code (pairing, actions, sidechain)."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from chow.claude import extract_claude

from .fixtures import make_claude_jsonl


class TestClaudeExtract(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        projects = Path(self._tmp.name) / "projects"
        self.jsonl = make_claude_jsonl(projects / "proj" / "uuid-1.jsonl")
        self.recs = list(
            extract_claude(
                "/tmp/claude-proj",
                cutoff_ms=0,
                projects_dir=projects,
            ),
        )

    def tearDown(self):
        self._tmp.cleanup()

    def test_extrai_as_interacoes(self):
        self.assertEqual(len(self.recs), 2)
        self.assertIn(
            "esse arquivo devia morar em docs/agents",
            self.recs[0]["text"],
        )

    def test_sidechain_ignorado(self):
        self.assertFalse(any("sidechain" in r["text"] for r in self.recs))
        self.assertFalse(all(r["reply"] == "" for r in self.recs))

    def test_reply_emparelhado(self):
        self.assertIn("Verdade, movo agora.", self.recs[0]["reply"])

    def test_action_write_resumida_com_caminho_relativo(self):
        self.assertIn("create: docs/agents/nota.md", self.recs[0]["actions"])


if __name__ == "__main__":
    unittest.main()
