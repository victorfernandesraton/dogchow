"""Testes da colheita incremental (watermark, merge, corrida com DB crescendo).

O objetivo central: NENHUM loop infinito — a extração incremental roda contra
o MESMO banco que a sessão viva do OpenCode está escrevendo em tempo real.
"""

import io
import json
import sqlite3
import threading
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory

from chow.cli import main
from chow.interactions import load_state, write_state

from .fixtures import make_opencode_db


class IncrementalTestCase(unittest.TestCase):
    """Base: root sintético + DB sintético + runner com stdout capturado."""

    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.root = Path(self._tmp.name) / "proj"
        self.root.mkdir(parents=True)
        self.db = make_opencode_db(
            Path(self._tmp.name) / "opencode.db",
            directory=str(self.root),
        )
        self._buf = io.StringIO()

    def tearDown(self):
        self._tmp.cleanup()

    def run_chow(self, *extra: str) -> str:
        buf = io.StringIO()
        with redirect_stdout(buf):
            main(
                [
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
                    *extra,
                ],
            )
        return buf.getvalue()

    def counts(self) -> dict:
        data = json.loads(
            (self.root / ".chow" / "interactions.json").read_text(
                encoding="utf-8",
            ),
        )
        return data["counts"]


class TestFirstHarvest(IncrementalTestCase):
    def test_primeira_colheita_e_full_e_escreve_state(self):
        self.run_chow()
        self.assertEqual(self.counts()["total"], 2)
        state = load_state(self.root)
        if state is None:
            self.fail("state.json deveria existir após a primeira colheita")
        self.assertGreater(state["last_harvest_ms"], 0)


class TestIncrementalDelta(IncrementalTestCase):
    def test_segunda_colheita_pega_o_delta(self):
        self.run_chow()
        before = self.counts()["total"]

        # nova interação chega na sessão ativa (message + part de resposta)
        conn = sqlite3.connect(self.db)
        conn.execute(
            "INSERT INTO session_message (id, session_id, type, seq,"
            " time_created, time_updated, data)"
            " VALUES ('m_u9', 'ses_A', 'user', 20, 5000, 5000, ?)",
            (json.dumps({"text": "agora o digest virou onboarding"}),),
        )
        conn.execute(
            "INSERT INTO session_message (id, session_id, type, seq,"
            " time_created, time_updated, data)"
            " VALUES ('m_a9', 'ses_A', 'assistant', 21, 5500, 5500, '{}')",
        )
        conn.execute(
            "INSERT INTO session_part (message_id, session_id, ordinal, type,"
            " call_id, time_created, time_updated, data)"
            " VALUES ('m_a9', 'ses_A', 1, 'text', NULL, 5500, 5500, ?)",
            (json.dumps({"type": "text", "text": "Isso, digest pronto."}),),
        )
        conn.commit()
        conn.close()

        self.run_chow()
        after = self.counts()["total"]
        self.assertEqual(after, before + 1)

        corpus = json.loads(
            (self.root / ".chow" / "interactions.json").read_text(
                encoding="utf-8",
            ),
        )
        new = [m for m in corpus["interactions"] if "onboarding" in m["text"]]
        self.assertTrue(new)
        self.assertIn("digest pronto", new[0]["reply"])  # reply emparelhado


class TestIncrementalDegenerate(IncrementalTestCase):
    def test_zero_sessoes_ativas_preserva_o_corpus(self):
        """O bug real: set vazio não pode virar 'extraia tudo'."""
        self.run_chow()
        before = self.counts()["total"]
        self.assertEqual(before, 2)

        state = load_state(self.root)
        if state is None:
            self.fail("state.json deveria existir após a primeira colheita")
        # água no relógio: nenhuma sessão ativa desde a última colheita
        write_state(self.root, state["last_harvest_ms"] + 10_000_000)

        # armadilha: interação NOVA com timestamp ANTIGO no DB — a extração
        # total (cutoff=0) a pegaria; incremental com 0 sessões ativas, não
        conn = sqlite3.connect(self.db)
        conn.execute(
            "INSERT INTO session_message (id, session_id, type, seq,"
            " time_created, time_updated, data)"
            " VALUES ('m_trap', 'ses_A', 'user', 50, 1500, 1500, ?)",
            (json.dumps({"text": "armadilha da extração total"}),),
        )
        conn.commit()
        conn.close()

        self.run_chow()
        after = self.counts()["total"]
        self.assertEqual(after, 2)  # corpus intacto — SEM regressão pra 12k


class TestMergeGrown(IncrementalTestCase):
    def test_interacao_crescida_substitui_a_antiga(self):
        self.run_chow()
        # a interação existente ganha reply/actions (sessão continuou)
        conn = sqlite3.connect(self.db)
        conn.execute(
            "INSERT INTO session_message (id, session_id, type, seq,"
            " time_created, time_updated, data)"
            " VALUES ('m_a1b', 'ses_A', 'assistant', 30,"
            " ?, ?, '{}')",
            (int((time.time() + 6) * 1000), int((time.time() + 6) * 1000)),
        )
        conn.execute(
            "INSERT INTO session_part (message_id, session_id, ordinal, type,"
            " call_id, time_created, time_updated, data)"
            " VALUES ('m_a1b', 'ses_A', 1, 'text', NULL, ?, ?, ?)",
            (
                int((time.time() + 6) * 1000),
                int((time.time() + 6) * 1000),
                json.dumps({"type": "text", "text": "Completando a resposta."}),
            ),
        )
        conn.commit()
        conn.close()

        self.run_chow()
        corpus = json.loads(
            (self.root / ".chow" / "interactions.json").read_text(
                encoding="utf-8",
            ),
        )
        # o growth cai na janela de pairing da ÚLTIMA interação
        grown = [m for m in corpus["interactions"] if m["text"] == "ok"]
        self.assertTrue(grown)
        self.assertIn("Completando a resposta.", grown[0]["reply"])


class TestNoInfiniteLoop(IncrementalTestCase):
    """O teste que faltava: extração incremental com o DB CRESCENDO em tempo
    real (mimica a sessão viva do OpenCode). Tem que TERMINAR."""

    def test_termina_com_escritas_concorrentes(self):
        self.run_chow()  # primeira colheita (full) + watermark

        stop = threading.Event()
        counter = {"n": 0}

        def writer():
            conn = sqlite3.connect(self.db)
            i = 0
            while not stop.is_set():
                i += 1
                seq = 100 + i
                ts = 6000 + i * 100
                conn.execute(
                    "INSERT INTO session_message (id, session_id, type, seq,"
                    " time_created, time_updated, data)"
                    " VALUES (?, 'ses_A', 'assistant', ?, ?, ?, '{}')",
                    (f"m_live{i}", seq, ts, ts),
                )
                conn.execute(
                    "INSERT INTO session_part (message_id, session_id,"
                    " ordinal, type, call_id, time_created, time_updated,"
                    " data) VALUES (?, 'ses_A', 1, 'text', NULL, ?, ?, ?)",
                    (
                        f"m_live{i}",
                        ts,
                        ts,
                        json.dumps(
                            {
                                "type": "text",
                                "text": f"linha viva {i} " + "x" * 200,
                            },
                        ),
                    ),
                )
                conn.commit()
                counter["n"] += 1
                time.sleep(0.01)
            conn.close()

        writer_thread = threading.Thread(target=writer)
        writer_thread.start()

        done = {"ok": False}
        error: list[Exception] = []

        def runner():
            try:
                buf = io.StringIO()
                with redirect_stdout(buf):
                    main(
                        [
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
                        ],
                    )
                done["ok"] = True
            except Exception as exc:  # pragma: no cover
                error.append(exc)

        runner_thread = threading.Thread(target=runner)
        runner_thread.start()
        runner_thread.join(timeout=30)
        stop.set()
        writer_thread.join(timeout=5)

        self.assertFalse(
            runner_thread.is_alive(),
            "colheita incremental TRAVOU com o DB crescendo — loop infinito",
        )
        if error:
            raise error[0]
        self.assertTrue(done["ok"])
        self.assertGreater(counter["n"], 0)  # o DB cresceu DE VERDADE no meio


if __name__ == "__main__":
    unittest.main()
