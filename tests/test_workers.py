"""Testes da resolução de workers (flag > env > auto)."""

import os
import unittest

from chow.brief import resolve_workers


class TestResolveWorkers(unittest.TestCase):
    def setUp(self):
        self._old = os.environ.pop("CHOW_WORKERS", None)

    def tearDown(self):
        os.environ.pop("CHOW_WORKERS", None)
        if self._old is not None:
            os.environ["CHOW_WORKERS"] = self._old

    def test_auto_e_pelo_menos_1(self):
        self.assertGreaterEqual(resolve_workers(None), 1)

    def test_env_sobrescreve_auto(self):
        os.environ["CHOW_WORKERS"] = "2"
        self.assertEqual(resolve_workers(None), 2)

    def test_flag_sobrescreve_env(self):
        os.environ["CHOW_WORKERS"] = "2"
        self.assertEqual(resolve_workers(8), 8)

    def test_um_desliga_o_pool(self):
        self.assertEqual(resolve_workers(1), 1)


if __name__ == "__main__":
    unittest.main()
