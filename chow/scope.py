# SPDX-License-Identifier: GPL-3.0-or-later
"""Resolução de escopo e detecção de contexto git.

A ferramenta identifica em que tipo de root está:

* **superprojeto** (com submódulos): escopo = raiz + submódulos (lidos de
  ``.gitmodules``, complementados por ``repos.toml`` e subdiretórios de 1º
  nível em disco);
* **root de submódulo** (``.git`` é um *arquivo* apontando para
  ``<super>/.git/modules/<nome>``): escopo = só aquele repo — subdiretórios
  dele não são repos;
* **repo simples**: escopo = a raiz;
* **fora de um repo**: escopo = o diretório dado.

Sessões em ``.git/modules/<repo>`` e ``worktrees/<repo>/<slug>/<repo>`` são
normalizadas para o submódulo correspondente.
"""

from __future__ import annotations

import configparser
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .i18n import _


@dataclass
class Scope:
    root: Path
    # nomes canônicos; "." representa a própria raiz
    names: set[str] = field(default_factory=set)
    # nome -> diretório absoluto (só para repos, não para a raiz)
    dirs: dict[str, Path] = field(default_factory=dict)
    # contexto git
    is_submodule: bool = False
    superproject: Path | None = None
    n_submodules: int = 0
    is_repo: bool = False


def git_toplevel(start: Path) -> Path | None:
    """Sobe de ``start`` até o primeiro diretório com ``.git``
    (dir ou arquivo)."""
    p = start.resolve()
    while True:
        if (p / ".git").exists():
            return p
        if p.parent == p:
            return None
        p = p.parent


_GIT_MODULES_DEPTH = 3  # .git/modules/<repo> → cand = parts[2]
_WORKTREE_DEPTH = 2  # worktrees/<repo>/... → cand = parts[1]


def _superproject_from_gitfile(root: Path) -> Path | None:
    g = root / ".git"
    if not g.is_file():
        return None
    m = re.search(
        r"gitdir:\s*(\S+)",
        g.read_text(encoding="utf-8", errors="replace"),
    )
    if not m:
        return None
    gitdir = (root / m.group(1)).resolve()  # <super>/.git/modules/<nome>
    parts = gitdir.parents
    # parents: [modules, .git, <super>] — o superprojeto é o 3º nível acima
    if len(parts) >= _GIT_MODULES_DEPTH and parts[1].name == ".git":
        return parts[_GIT_MODULES_DEPTH - 1]
    return None


def gitmodules_paths(root: Path) -> dict[str, Path]:
    """Lê ``.gitmodules`` (formato git-config) → {nome: caminho_absoluto}."""
    f = root / ".gitmodules"
    if not f.is_file():
        return {}
    cp = configparser.ConfigParser()
    try:
        cp.read_string(f.read_text(encoding="utf-8"))
    except configparser.Error:
        return {}
    out: dict[str, Path] = {}
    for sec in cp.sections():
        if sec.startswith("submodule"):
            path = cp[sec].get("path")
            if path:
                out[Path(path).name] = root / path
    return out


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
    excl = set(exclude)

    g = root / ".git"
    if g.is_file():
        # root de submódulo: subdiretórios não são repos
        return Scope(
            root=root,
            names={"."},
            dirs={},
            is_submodule=True,
            superproject=_superproject_from_gitfile(root),
            n_submodules=0,
            is_repo=True,
        )

    if not g.exists():
        # fora de um repo: tudo sob a raiz conta como a raiz
        return Scope(root=root, names={"."}, dirs={}, is_repo=False)

    # superprojeto ou repo simples: submódulos de .gitmodules + repos.toml
    known: dict[str, Path] = dict(gitmodules_paths(root))
    known.update(load_repos_toml(root))
    # subdiretórios de 1º nível existentes em disco cobrem repos fora dos dois
    for child in sorted(root.iterdir()):
        if (
            child.is_dir()
            and not child.name.startswith(".")
            and child.name not in known
        ):
            known[child.name] = child
    known = {k: v for k, v in known.items() if k not in excl}
    n_sub = len(gitmodules_paths(root))
    return Scope(
        root=root,
        names=set(known) | {"."},
        dirs=known,
        is_submodule=False,
        superproject=None,
        n_submodules=n_sub,
        is_repo=True,
    )


def _map_parts(parts: tuple[str, ...], scope: Scope) -> str | None:
    """Componentes do caminho relativo → nome canônico do repo."""
    if parts[0] == ".git":
        # .git/modules/<repo>/<...> — o nome do submódulo é o 3º componente
        if len(parts) >= _GIT_MODULES_DEPTH and parts[1] == "modules":
            cand = parts[_GIT_MODULES_DEPTH - 1]
        else:
            return None
    elif parts[0] == "worktrees":
        # worktrees/<repo>/<slug>/<repo> — o repo é o 2º componente
        if len(parts) >= _WORKTREE_DEPTH:
            cand = parts[_WORKTREE_DEPTH - 1]
        else:
            return None
    else:
        cand = parts[0]
    if cand in scope.names:
        return cand
    return None  # dir de 1º nível fora do escopo (excluído/desconhecido)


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
    if scope.is_submodule:
        # root de submódulo: tudo sob ele é o próprio repo
        return "."
    return _map_parts(parts, scope)


def display_name(repo: str, scope: Scope) -> str:

    if repo == ".":
        return f"{scope.root.name} ({_('root')})"
    return repo


def describe_context(scope: Scope) -> str:

    if scope.is_submodule:
        if scope.superproject:
            return _("submodule root (submodule of {super})").format(
                super=scope.superproject,
            )
        return _("submodule root")
    if scope.is_repo and scope.n_submodules:
        return _("superproject with {n} submodules").format(
            n=scope.n_submodules,
        )
    if scope.is_repo:
        return _("plain repo (no submodules)")
    return _("outside a git repository")
