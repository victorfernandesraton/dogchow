"""Resolução de escopo: quais diretórios/repos counts como "o projeto".

Lê ``repos.toml`` da raiz (quando existir) e também aceita subdiretórios de
primeiro nível existentes em disco. Sessões em ``.git/modules/<repo>`` e
``worktrees/<repo>/<slug>/<repo>`` são normalizadas para o submódulo
correspondente.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Scope:
    root: Path
    # nomes canônicos; "." representa a própria raiz
    names: set[str] = field(default_factory=set)
    # nome -> diretório absoluto (só para repos, não para a raiz)
    dirs: dict[str, Path] = field(default_factory=dict)


def load_repos_toml(root: Path) -> dict[str, Path]:
    """Extrai ``[[repos]] dir = ...`` do repos.toml da raiz, se existir."""
    f = root / "repos.toml"
    if not f.is_file():
        return {}
    try:
        data = tomllib.loads(f.read_text(encoding="utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError):
        return {}
    out: dict[str, Path] = {}
    for entry in data.get("repos", []):
        d = entry.get("dir")
        if d:
            out[d] = root / d
    return out


def resolve_scope(root: Path, exclude: list[str]) -> Scope:
    root = root.expanduser().resolve()
    known = load_repos_toml(root)
    # subdiretórios de primeiro nível existentes em disco cobrem repos fora do
    # repos.toml (ex.: pastas legadas que ainda têm sessões)
    for child in sorted(root.iterdir()):
        if child.is_dir() and not child.name.startswith(".") and child.name not in known:
            known[child.name] = child
    excl = set(exclude)
    known = {k: v for k, v in known.items() if k not in excl}
    return Scope(root=root, names=set(known) | {"."}, dirs=known)


def normalize_directory(path: str, scope: Scope) -> str | None:
    """Mapeia um diretório absoluto de sessão para o nome canônico do repo.

    Retorna ``"."`` para sessões na própria raiz, ``None`` se estiver fora do
    escopo.
    """
    p = Path(path)
    try:
        rel = p.relative_to(scope.root)
    except ValueError:
        return None
    parts = rel.parts
    if not parts:
        return "."
    if parts[0] == ".git":
        if len(parts) >= 3 and parts[1] == "modules":
            cand = parts[2]
        else:
            return None
    elif parts[0] == "worktrees":
        if len(parts) >= 2:
            cand = parts[1]
        else:
            return None
    else:
        cand = parts[0]
    if cand in scope.names:
        return cand
    return "."


def display_name(repo: str, scope: Scope) -> str:
    if repo == ".":
        return f"{scope.root.name} (raiz)"
    return repo
