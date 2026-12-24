"""Testes de scope (contexto git), noise filter e merge do léxico."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from chow.lexicon import default_lexicon_path, load_lexicon
from chow.noise import is_noise
from chow.scope import normalize_directory, resolve_scope


def _make_root(tmp: Path) -> Path:
    root = tmp / "proj"
    (root / ".git").mkdir(parents=True)  # superprojeto
    (root / "repos.toml").write_text(
        'version = 1\n[[repos]]\ndir = "popapi"\n',
        encoding="utf-8",
    )
    (root / "popapi").mkdir()
    (root / "app").mkdir()  # excluído por padrão
    sub = root / "popbff"
    sub.mkdir()
    (sub / ".git").write_text(
        "gitdir: ../.git/modules/popbff\n",
        encoding="utf-8",
    )
    return root


class TestScope(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.root = _make_root(Path(self._tmp.name))
        self.scope = resolve_scope(self.root, exclude=["app"])

    def tearDown(self):
        self._tmp.cleanup()

    def test_submodulo_por_git_file(self):
        sub = resolve_scope(self.root / "popbff", exclude=[])
        self.assertTrue(sub.is_submodule)
        self.assertEqual(sub.names, {"."})

    def test_normaliza_sessoes(self):
        self.assertEqual(
            normalize_directory(f"{self.root}/popapi", self.scope),
            "popapi",
        )
        self.assertEqual(
            normalize_directory(f"{self.root}/app", self.scope),
            None,
        )
        self.assertEqual(
            normalize_directory(f"{self.root}/.git/modules/popapi", self.scope),
            "popapi",
        )
        self.assertEqual(
            normalize_directory(
                f"{self.root}/worktrees/popapi/slug/popapi",
                self.scope,
            ),
            "popapi",
        )
        self.assertEqual(normalize_directory(str(self.root), self.scope), ".")

    def test_submodulo_root_mapeia_tudo_para_raiz(self):
        sub_scope = resolve_scope(self.root / "popbff", exclude=[])
        self.assertEqual(
            normalize_directory(f"{self.root}/popbff/src/deep", sub_scope),
            ".",
        )


class TestNoise(unittest.TestCase):
    def setUp(self):
        self.lex = load_lexicon([default_lexicon_path()])

    def test_aprovacoes_sao_ruido(self):
        self.assertTrue(is_noise("ok", self.lex))
        self.assertTrue(is_noise("sim", self.lex))

    def test_resposta_de_opcao_e_ruido(self):
        self.assertTrue(
            is_noise("Sim, rodar e entregar (Recomendado)", self.lex),
        )

    def test_instrucao_real_nao_e_ruido(self):
        self.assertFalse(
            is_noise(
                "nao cara vamos la de novo, nada de mock, "
                "teste levantando o app",
                self.lex,
            ),
        )

    def test_curta_sem_conteudo_e_ruido(self):
        self.assertTrue(is_noise("1", self.lex))


class TestLexiconMerge(unittest.TestCase):
    def test_camada_acumula_regra_e_novo_tema(self):
        with TemporaryDirectory() as tmp:
            layer = Path(tmp) / "layer.toml"
            layer.write_text(
                'schema = 1\n\n[[theme]]\nname = "tests"\n\n  [[theme.rules]]\n'
                "  weight = 2.0\n  pattern = '\\\\bplaywright\\\\b'\n"
                '  label = "playwright"\n\n[[theme]]\nname = "tool"\n'
                'description = "Tooling"\nhint = ""\n\n  [[theme.rules]]\n'
                "  weight = 3.0\n  pattern = '\\\\bsonarqube\\\\b'\n"
                '  label = "sonar"\n',
                encoding="utf-8",
            )
            lex = load_lexicon([default_lexicon_path(), layer])
            tests = lex.theme("tests")
            if tests is None:
                self.fail("tema tests deve existir no default")
            labels = [r.label for r in tests.rules]
            self.assertIn("playwright", labels)  # acumulou na existente
            tool = lex.theme("tool")
            if tool is None:
                self.fail("tema tool deve existir após a camada")
            self.assertEqual(tool.description.get("en"), "Tooling")  # novo tema
            self.assertEqual(tool.display.get("en"), "tool")

    def test_string_de_descricao_vira_somente_en(self):
        with TemporaryDirectory() as tmp:
            layer = Path(tmp) / "layer.toml"
            layer.write_text(
                'schema = 1\n[[theme]]\nname = "tests"\n'
                'description = "Tests suite"\n',
                encoding="utf-8",
            )
            lex = load_lexicon([default_lexicon_path(), layer])
            t = lex.theme("tests")
            if t is None:
                self.fail("tema tests deve existir no default")
            self.assertEqual(t.description, {"en": "Tests suite"})


if __name__ == "__main__":
    unittest.main()
