"""Testes do report (estatísticas por padrão, taxonomia, dossiê por sessão)."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from chow.brief import ReportOptions, render_report
from chow.lexicon import default_lexicon_path, load_lexicon

CURATED = [
    {
        "id": "a1",
        "session_id": "s1",
        "session_title": "T1",
        "repo": "popbff",
        "date": "2026-12-01",
        "time_ms": 1000,
        "text": "nada de mock, teste levantando o app",
        "reply": "Ajusto agora.",
        "actions": ["edit: src/app.ts"],
    },
    {
        "id": "c3",
        "session_id": "s2",
        "session_title": "T2",
        "repo": "popapi",
        "date": "2026-12-02",
        "time_ms": 3000,
        "text": "o gate de CTA é no BFF",
        "reply": "Entendi.",
        "actions": [],
    },
]


class TestReport(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.lex = load_lexicon([default_lexicon_path()])

    def tearDown(self):
        self._tmp.cleanup()

    def _render(self, group="session", cap=40):
        opts = ReportOptions(
            top_per_theme=6,
            lang="en",
            group=group,
            dossier_cap=cap,
        )
        return render_report(CURATED, self.root, lex=self.lex, options=opts)

    def test_taxonomia_presente(self):
        text = self._render()
        for cat in (
            "**doc**",
            "**agentic**",
            "**harness**",
            "**code**",
            "**nothing**",
        ):
            self.assertIn(cat, text)
        self.assertIn("Litmus test", text)

    def test_estatisticas_por_padrao(self):
        text = self._render()
        self.assertIn("## Recurring pain points (statistics)", text)
        self.assertIn("| tests — Tests (", text)  # ranking automático
        self.assertIn("evidence: [a1]", text)  # diretriz com id

    def test_nenhuma_mencao_a_signals(self):
        text = self._render()
        self.assertNotIn("signals", text.lower())

    def test_dossie_com_par_user_agent(self):
        text = self._render()
        self.assertIn("## Interactions (curated, grouped by session)", text)
        self.assertIn("## T1", text)
        self.assertIn("**user:**", text)
        self.assertIn("**agent:**", text)
        self.assertIn("edit: src/app.ts", text)

    def test_cap_limita_dossie(self):
        text = self._render(cap=1)
        self.assertEqual(text.count("**user:**"), 1)

    def test_group_flat_nao_agrupa_por_sessao(self):
        text = self._render(group="score")
        self.assertNotIn("## T1", text)


if __name__ == "__main__":
    unittest.main()
