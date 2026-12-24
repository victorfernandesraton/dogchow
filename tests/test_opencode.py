"""Testes do extrator OpenCode (v2 + legado, pairing, ações, dedupe)."""

import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from chow.opencode import extract_opencode

from .fixtures import make_opencode_db

# offset da 1ª resposta do agente na fixture (fronteira do cutoff)
FIRST_REPLY_OFFSET_MS = 1500


class TestOpenCodeExtract(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.base_ts = int(time.time() * 1000)
        self.db = make_opencode_db(
            Path(self._tmp.name) / "opencode.db",
            base_ts=self.base_ts,
        )
        self.root = "/tmp/proj"
        self.recs = list(
            extract_opencode(self.root, cutoff_ms=0, db_path=self.db),
        )

    def tearDown(self):
        self._tmp.cleanup()

    def test_extrai_duas_interacoes_da_sessao_principal(self):
        self.assertEqual(len(self.recs), 2)
        self.assertTrue(all(r["session_id"] == "ses_A" for r in self.recs))

    def test_subagente_excluido_por_parent_id(self):
        self.assertFalse(any(r["session_id"] == "ses_SUB" for r in self.recs))

    def test_reply_emparelhado_com_a_mensagem_do_usuario(self):
        first = self.recs[0]
        self.assertIn("Entendido, ajusto o teste.", first["reply"])
        self.assertIn("Pronto, teste reescrito.", first["reply"])

    def test_actions_extraidas_da_janela(self):
        first = self.recs[0]
        self.assertIn("edit: src/app.ts", first["actions"])

    def test_actions_shell_resumido(self):
        second = self.recs[1]
        self.assertIn("bash: npm run test:all", second["actions"])

    def test_actions_deduplicadas_na_mesma_janela(self):
        first = self.recs[0]
        edits = [a for a in first["actions"] if a.startswith("edit:")]
        self.assertEqual(len(edits), 1)  # duas edits no mesmo arquivo → 1 ação

    def test_mensagem_curta_ruidosa_preservada_no_json(self):
        second = self.recs[1]
        self.assertEqual(second["text"], "ok")  # marcação é papel da curadoria

    def test_dedupe_legado_v2_por_id(self):
        # m_u1 existe no v2 e no legado com o mesmo texto: só 1 registro
        u1 = [r for r in self.recs if r["text"].startswith("nao cara")]
        self.assertEqual(len(u1), 1)
        self.assertFalse(
            "nada de mock, teste levantando o app nada de mock"
            in u1[0]["text"],
        )

    def test_cutoff_filtra_por_tempo(self):
        recs = list(
            extract_opencode(
                self.root,
                cutoff_ms=self.base_ts + FIRST_REPLY_OFFSET_MS,
                db_path=self.db,
            ),
        )
        self.assertTrue(
            all(
                r["time_ms"] >= self.base_ts + FIRST_REPLY_OFFSET_MS
                for r in recs
            ),
        )
        self.assertEqual(len(recs), 1)


if __name__ == "__main__":
    unittest.main()
