"""Testes de curadoria (interactions.json), dossiê e digest."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from chow.dossier import render_digest, render_dossier, render_groups
from chow.interactions import (
    curated,
    load_interactions,
    mark_noise,
    write_interactions,
)
from chow.lexicon import default_lexicon_path, load_lexicon
from chow.scope import resolve_scope

FIX = [
    {
        "id": "a1",
        "source": "opencode",
        "session_id": "s1",
        "session_title": "T1",
        "repo": "popbff",
        "directory": "/r/popbff",
        "time_ms": 1000,
        "date": "2026-12-01",
        "text": "nada de mock, teste levantando o app",
        "reply": "Ajusto agora.",
        "actions": ["edit: src/app.ts"],
        "noisy": False,
    },
    {
        "id": "b2",
        "source": "opencode",
        "session_id": "s1",
        "session_title": "T1",
        "repo": "popbff",
        "directory": "/r/popbff",
        "time_ms": 2000,
        "date": "2026-12-01",
        "text": "ok",
        "reply": "",
        "actions": [],
        "noisy": True,
    },
    {
        "id": "c3",
        "source": "opencode",
        "session_id": "s2",
        "session_title": "T2",
        "repo": "popapi",
        "directory": "/r/popapi",
        "time_ms": 3000,
        "date": "2026-12-02",
        "text": "o gate de CTA é no BFF, o popapi é dummy",
        "reply": "Entendi.",
        "actions": [],
        "noisy": False,
    },
]


class TestCuradoria(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.scope = resolve_scope(self.root, exclude=[])

    def tearDown(self):
        self._tmp.cleanup()

    def test_mark_noise_nao_descarta(self):
        inter = [dict(m) for m in FIX]
        lex = load_lexicon([default_lexicon_path()])
        n = mark_noise(inter, lex)
        self.assertEqual(len(inter), 3)
        self.assertEqual(n, sum(1 for m in inter if m["noisy"]))
        self.assertTrue(next(m for m in inter if m["id"] == "b2")["noisy"])

    def test_roundtrip_interactions_json(self):
        inter = [dict(m) for m in FIX]
        path = self.root / "interactions.json"
        write_interactions(path, inter, self.scope)
        loaded, meta = load_interactions(path)
        self.assertEqual(len(loaded), 3)
        self.assertEqual(meta["counts"]["noisy"], 1)
        self.assertIn("reply", loaded[0])
        self.assertEqual(curated(loaded), [loaded[0], loaded[2]])


class TestDossier(unittest.TestCase):
    def test_group_session_organiza_por_sessao(self):
        text = render_dossier(curated(FIX), group="session")
        self.assertIn("## T1", text)
        self.assertIn("## T2", text)
        self.assertIn("[a1]", text)
        self.assertIn("**agent:** “Ajusto agora.”", text)
        self.assertIn("**actions:** edit: src/app.ts", text)
        self.assertNotIn("ok", text.replace("ok,", ""))  # ruidoso fora

    def test_group_flat_sem_cabecalo_de_sessao(self):
        text = render_groups(curated(FIX), group="score")
        self.assertNotIn("## T1", text)
        self.assertIn("[c3]", text)


class TestDigest(unittest.TestCase):
    def test_secoes_do_digest(self):
        root = self._make_root()
        text = render_digest(FIX, root, repo=None)
        self.assertIn("## Recent decisions", text)
        self.assertIn("[a1]", text)
        self.assertIn("## Rules already adopted", text)
        self.assertIn("nada de mock", text)  # regra do AGENTS.md do root
        self.assertIn("## Stack neighbours", text)

    def test_filtro_por_repo(self):
        root = self._make_root()
        text = render_digest(FIX, root, repo="popapi")
        self.assertNotIn("[a1]", text)  # popbff fora
        self.assertIn("[c3]", text)

    def _make_root(self) -> Path:
        root = self._tmp_dir / "proj"
        (root / ".git").mkdir(parents=True)
        (root / "AGENTS.md").write_text(
            "# Regras\n- nada de mock, teste levanta o app\n",
            encoding="utf-8",
        )
        (root / "repos.toml").write_text(
            'version = 1\n[[repos]]\ndir = "popbff"\n',
            encoding="utf-8",
        )
        return root

    def setUp(self):
        self._tmp = TemporaryDirectory()
        self._tmp_dir = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
