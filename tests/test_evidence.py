"""Testes de evidence (scoring de signals sobre interações + csv)."""

import unittest

from chow.evidence import filter_candidates, make_id, render
from chow.lexicon import default_lexicon_path, load_lexicon

LEX = load_lexicon([default_lexicon_path()])

# mesmo limiar default da CLI (evidence --min-score)
MIN_SCORE = 2.0

MSGS: list[dict] = [
    {
        "id": "a1",
        "repo": "popbff",
        "date": "2026-12-01",
        "text": "nada de mock, teste levantando o app, sua suite ta errada",
    },
    {
        "id": "b2",
        "repo": "popapi",
        "date": "2026-12-02",
        "text": "ok pode seguir",
    },
]


class TestEvidence(unittest.TestCase):
    def test_make_id_estavel(self):
        self.assertEqual(
            make_id(
                {
                    "source": "opencode",
                    "session_id": "s",
                    "time_ms": 1,
                    "text": "abc",
                },
            ),
            make_id(
                {
                    "source": "opencode",
                    "session_id": "s",
                    "time_ms": 1,
                    "text": "abc",
                },
            ),
        )

    def test_scoring_classifica_e_filtra(self):
        scored: list[dict] = []
        for m in MSGS:
            m2 = dict(m)
            m2.update(LEX.score(m2["text"]))
            scored.append(m2)
        self.assertGreater(scored[0]["complaint_score"], 0)
        self.assertEqual(scored[1]["complaint_score"], 0)
        kept = [m for m in scored if m["complaint_score"] >= MIN_SCORE]
        self.assertEqual([m["id"] for m in kept], ["a1"])
        rows = render(kept, fmt="tsv")
        self.assertIn("a1", rows)
        self.assertIn("popbff", rows)
        self.assertIn("theme", rows.splitlines()[0])

    def test_filter_candidates_por_tema_e_repo(self):
        cands = [
            {
                "id": "a1",
                "top_theme": "tests",
                "repo": "popbff",
                "complaint_score": 5,
            },
            {
                "id": "b2",
                "top_theme": "components",
                "repo": "popapi",
                "complaint_score": 5,
            },
        ]
        self.assertEqual(
            [c["id"] for c in filter_candidates(cands, theme="tests")],
            ["a1"],
        )
        self.assertEqual(
            [c["id"] for c in filter_candidates(cands, repo="popapi")],
            ["b2"],
        )
        self.assertEqual(
            [c["id"] for c in filter_candidates(cands, min_score=9)],
            [],
        )


if __name__ == "__main__":
    unittest.main()
