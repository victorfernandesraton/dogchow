# SPDX-License-Identifier: GPL-3.0-or-later
"""Léxico configurável via TOML — nada de classificação hardcoded.

As regras (temas, pesos, marcadores de reclamação, filtro de ruído) vivem em
arquivos TOML. O default vem embutido no pacote (``lexicon.toml``) e pode ser
estendido/overridado por camada:

1. embutido no pacote (``chow/lexicon.toml``)
2. do usuário: ``~/.config/chow/lexicon.toml`` (respeita
   ``XDG_CONFIG_HOME``)
3. do projeto analisado: ``<root>/.chow.toml``
4. explícito via ``--lexicon <caminho>`` (última palavra)

Semântica de merge entre camadas:

* ``[[complaint]]`` — regras são **acumuladas** (todas as camadas contam);
* ``[[theme]]`` — temas novos são adicionados; temas existentes recebem as
  regras novas **acumuladas** e ``description``/``hint`` sobrescritos quando
  não vazios;
* ``[noise]`` — ``approvals``/``patterns`` acumulados; ``min_len``
  sobrescrito se presente.

Para criar seu próprio léxico a partir do default::

    chow init          # copia o lexicon.toml embutido para ./
    # edite lexicon.toml e rode com --lexicon lexicon.toml
"""

from __future__ import annotations

import re
import tomllib
from collections import Counter
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path

SUPPORTED_SCHEMA = 1


@dataclass
class Rule:
    weight: float
    pattern: re.Pattern[str]
    label: str = ""


@dataclass
class Theme:
    name: str
    # metadados bilíngues (lang -> texto); vêm 100% do TOML, nada no código
    display: dict[str, str] = field(default_factory=dict)
    description: dict[str, str] = field(default_factory=dict)
    hint: dict[str, str] = field(default_factory=dict)
    rules: list[Rule] = field(default_factory=list)
    gate: re.Pattern[str] | None = None


@dataclass
class NoiseConfig:
    approvals: set[str] = field(default_factory=set)
    patterns: list[re.Pattern[str]] = field(default_factory=list)
    gate: re.Pattern[str] | None = None
    min_len: int = 15


@dataclass
class Lexicon:
    themes: list[Theme]
    complaint: list[Rule]
    noise: NoiseConfig

    def theme(self, name: str) -> Theme | None:
        return self._by_name.get(name)

    def __post_init__(self) -> None:
        self._by_name = {t.name: t for t in self.themes}

    # ---------------- gates + scoring ----------------

    def rebuild_gates(self) -> None:
        """Compila uniões por tema/marcadores/ruído (pré-filtro de score).

        search(união) casa sse algum pattern individual casa — semântica
        exata preservada; as regras individuais só rodam nos acertos.
        """
        for theme in self.themes:
            if theme.rules:
                union = "|".join(
                    f"(?:{r.pattern.pattern})" for r in theme.rules
                )
                theme.gate = re.compile(union, re.IGNORECASE)
            else:
                theme.gate = None
        if self.complaint:
            union = "|".join(f"(?:{r.pattern.pattern})" for r in self.complaint)
            self._complaint_gate = re.compile(union, re.IGNORECASE)
        else:
            self._complaint_gate = None
        if self.noise.patterns:
            union = "|".join(f"(?:{p.pattern})" for p in self.noise.patterns)
            self.noise.gate = re.compile(union, re.IGNORECASE)
        else:
            self.noise.gate = None

    def score(self, text: str) -> dict:
        theme_scores = {t.name: 0.0 for t in self.themes}
        matched: dict[str, list[str]] = {t.name: [] for t in self.themes}
        complaint = 0.0
        for theme in self.themes:
            if theme.gate is not None and not theme.gate.search(text):
                continue  # nenhum pattern deste tema casa neste texto
            for rule in theme.rules:
                if rule.pattern.search(text):
                    theme_scores[theme.name] += rule.weight
                    if rule.label:
                        matched[theme.name].append(rule.label)
        gate = self._complaint_gate
        if gate is None or gate.search(text):
            complaint = sum(
                r.weight for r in self.complaint if r.pattern.search(text)
            )
        top_theme = max(theme_scores, key=lambda t: theme_scores[t])
        if theme_scores[top_theme] == 0.0:
            top_theme = None
        terms = Counter(t for ts in matched.values() for t in ts)
        return {
            "theme_scores": theme_scores,
            "top_theme": top_theme,
            "matched_terms": [t for t, _c in terms.most_common(5)],
            "complaint_score": round(complaint, 1),
        }


def _compile(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, re.IGNORECASE)


def default_lexicon_path() -> Path:
    return Path(str(resources.files("chow").joinpath("lexicon.toml")))


def user_lexicon_path() -> Path:
    base = Path.home() / ".config"
    if xdg := __import__("os").environ.get("XDG_CONFIG_HOME"):
        base = Path(xdg)
    return base / "chow" / "lexicon.toml"


def project_lexicon_path(root: Path) -> Path:
    return root / ".chow.toml"


def discover_lexicon_paths(
    root: Path,
    explicit: Path | None = None,
) -> list[Path]:
    paths = [default_lexicon_path()]
    user = user_lexicon_path()
    if user.is_file():
        paths.append(user)
    proj = project_lexicon_path(root)
    if proj.is_file():
        paths.append(proj)
    if explicit:
        paths.append(explicit)
    return paths


def _read_toml(path: Path) -> dict:
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
        raise SystemExit(f"lexicon inválido em {path}: {e}") from e
    schema = data.get("schema", SUPPORTED_SCHEMA)
    if schema != SUPPORTED_SCHEMA:
        raise SystemExit(
            f"lexicon em {path} usa schema {schema!r}; "
            f"suportado: {SUPPORTED_SCHEMA}",
        )
    return data


def _load_layer(data: dict, lex: Lexicon) -> None:
    # complaint: acumula
    for r in data.get("complaint", []):
        lex.complaint.append(
            Rule(
                weight=float(r.get("weight", 1.0)),
                pattern=_compile(r["pattern"]),
            ),
        )
    # themes: merge por nome
    for t in data.get("theme", []):
        name = t.get("name")
        if not name:
            continue
        existing = lex.theme(name)
        if existing is None:
            theme = Theme(name=name)
            lex.themes.append(theme)
            lex._by_name[name] = theme
        else:
            theme = existing

        def _lang_dict(value) -> dict[str, str]:
            # string → aplica no idioma EN
            # (tabela {pt=..., en=...} → por idioma)
            if isinstance(value, dict):
                return {str(k): str(v) for k, v in value.items() if v}
            if isinstance(value, str) and value:
                return {"en": value}  # configs são EN; PT vem do gettext
            return {}

        theme.display.update(_lang_dict(t.get("display")))
        theme.description.update(_lang_dict(t.get("description")))
        theme.hint.update(_lang_dict(t.get("hint")))
        for r in t.get("rules", []):
            theme.rules.append(
                Rule(
                    weight=float(r.get("weight", 1.0)),
                    pattern=_compile(r["pattern"]),
                    label=r.get("label", ""),
                ),
            )
    # noise: acumula listas, sobrescreve escalares
    noise = data.get("noise", {})
    lex.noise.approvals.update(a.lower() for a in noise.get("approvals", []))
    lex.noise.patterns.extend(_compile(p) for p in noise.get("patterns", []))
    if "min_len" in noise:
        lex.noise.min_len = int(noise["min_len"])


def load_lexicon(paths: list[Path]) -> Lexicon:
    lex = Lexicon(themes=[], complaint=[], noise=NoiseConfig())
    for path in paths:
        _load_layer(_read_toml(path), lex)
    lex.rebuild_gates()
    return lex


def init_lexicon(out: Path) -> Path:
    """Copia o léxico default embutido para ``out`` (para o usuário editar)."""
    out.write_text(
        default_lexicon_path().read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    return out
