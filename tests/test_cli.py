"""Testes de CLI: exercitam os comandos reais do chow (in-process).

Cada teste roda ``chow.cli.main([...])`` como o binário faria, com stdout
capturado, contra fixtures sintéticas — sem tocar no DB/OpenCode real.
"""

import io
import json
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory

from chow.cli import main

from .fixtures import make_opencode_db


class CliTestCase(unittest.TestCase):
    """Base: root sintético + DB sintético + stdout capturado."""

    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.root = Path(self._tmp.name) / "proj"
        self.root.mkdir(parents=True)
        self.db = make_opencode_db(
            Path(self._tmp.name) / "opencode.db",
            directory=str(self.root),
        )

    def tearDown(self):
        self._tmp.cleanup()

    def run_cli(self, *argv: str) -> str:
        buf = io.StringIO()
        with redirect_stdout(buf):
            main(list(argv))
        return buf.getvalue()

    def curate(self) -> str:
        """Curate com DB sintético e janela cobrindo as fixtures (1970)."""
        return self.run_cli(
            "--root",
            str(self.root),
            "--db",
            str(self.db),
            "--source",
            "opencode",
            "--lang",
            "en",
            "--since",
            "1969-12-31",
        )

    def chow_dir(self) -> Path:
        return self.root / ".chow"


class TestDefaultCurate(CliTestCase):
    def test_um_comando_gera_tudo(self):
        self.curate()
        chow = self.chow_dir()
        self.assertTrue((chow / "interactions.json").is_file())
        self.assertTrue((chow / "report.md").is_file())
        # artifacts antigos não existem mais
        self.assertFalse((chow / "dossier.md").exists())
        self.assertFalse((chow / "brief.md").exists())

    def test_report_embute_estatisticas_e_dossie(self):
        self.curate()
        text = (self.chow_dir() / "report.md").read_text(encoding="utf-8")
        self.assertIn("## Recurring pain points (statistics)", text)
        self.assertIn("| tests — Tests (", text)  # ranking automático
        self.assertIn("## Interactions (curated, grouped by session)", text)
        self.assertIn("**agent:**", text)  # par user + agent
        self.assertIn("edit: src/app.ts", text)  # ações do agente
        self.assertNotIn("signals", text.lower())  # conceito extinto

    def test_interactions_json_guarda_noisy(self):
        self.curate()
        data = json.loads(
            (self.chow_dir() / "interactions.json").read_text(encoding="utf-8"),
        )
        self.assertEqual(data["counts"]["total"], 2)
        self.assertEqual(
            data["counts"]["noisy"],
            1,
        )  # "ok" marcado, não descartado
        self.assertIn("reply", data["interactions"][0])


class TestReportCommand(CliTestCase):
    def setUp(self):
        super().setUp()
        self.curate()

    def test_sem_flag_grava_report(self):
        (self.chow_dir() / "report.md").unlink()
        out = self.run_cli("report", "--root", str(self.root))
        self.assertIn("Report written", out)
        self.assertTrue((self.chow_dir() / "report.md").is_file())

    def test_stdout_nao_grava(self):
        before = (self.chow_dir() / "report.md").read_text(encoding="utf-8")
        out = self.run_cli("report", "--root", str(self.root), "--stdout")
        self.assertIn("# chow report", out)
        self.assertEqual(
            (self.chow_dir() / "report.md").read_text(encoding="utf-8"),
            before,
        )

    def test_group_score_nao_agrupa_sessao(self):
        out = self.run_cli(
            "report",
            "--root",
            str(self.root),
            "--stdout",
            "--group",
            "score",
        )
        self.assertNotIn("## T1", out)


class TestDigest(CliTestCase):
    def setUp(self):
        super().setUp()
        self.curate()

    def test_stdout_traz_secoes(self):
        out = self.run_cli("digest", "--root", str(self.root), "--stdout")
        self.assertIn("# chow digest", out)
        self.assertIn("## Recent decisions", out)
        self.assertIn("## Rules already adopted", out)  # sem AGENTS.md → linha
        self.assertIn("## Stack neighbours", out)

    def test_grava_arquivo(self):
        out = self.run_cli("digest", "--root", str(self.root))
        self.assertIn("Digest written", out)
        self.assertTrue((self.chow_dir() / "digest-root.md").is_file())


class TestEvidence(CliTestCase):
    def setUp(self):
        super().setUp()
        self.curate()

    def test_csv_com_header_e_linha(self):
        out = self.run_cli(
            "evidence",
            "--root",
            str(self.root),
            "--format",
            "csv",
            "--min-score",
            "2",
            "--limit",
            "1",
        )
        lines = [row for row in out.splitlines() if row.strip()]
        self.assertEqual(
            lines[0].split(",")[:5],
            ["id", "date", "repo", "theme", "score"],
        )
        self.assertLessEqual(len(lines), 2)

    def test_tsv(self):
        out = self.run_cli(
            "evidence",
            "--root",
            str(self.root),
            "--format",
            "tsv",
            "--min-score",
            "0",
            "--limit",
            "1",
        )
        self.assertIn("\t", out)


class TestInitAgents(CliTestCase):
    def test_cria_e_e_idempotente(self):
        self.run_cli("init-agents", "--root", str(self.root), "--lang", "en")
        agents = self.root / "AGENTS.md"
        self.assertTrue(agents.is_file())
        self.run_cli("init-agents", "--root", str(self.root), "--lang", "en")
        text = agents.read_text(encoding="utf-8")
        self.assertEqual(text.count("<!-- chow:start -->"), 1)


class TestClean(CliTestCase):
    def setUp(self):
        super().setUp()
        self.curate()

    def test_dry_run_nao_remove(self):
        self.curate()
        out = self.run_cli("clean", "--root", str(self.root), "--dry-run")
        self.assertIn("would remove", out)
        self.assertTrue((self.chow_dir() / "report.md").is_file())

    def test_remove_artefatos(self):
        self.curate()
        out = self.run_cli("clean", "--root", str(self.root))
        self.assertIn("removed", out)
        self.assertFalse(self.chow_dir().exists())


class TestSubcommandRemoved(CliTestCase):
    def test_subcomandos_mortos_sao_rejeitados(self):
        for dead in ("brief", "dossier", "signals", "mine", "update"):
            with self.assertRaises(SystemExit):
                main([dead])


if __name__ == "__main__":
    unittest.main()
