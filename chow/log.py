# SPDX-License-Identifier: GPL-3.0-or-later
"""Log da tool via ``logging`` (stdlib).

``--verbose`` (ou env ``CHOW_VERBOSE=1``) liga DEBUG com tempos acumulados
desde o startup; sem ele, só WARNING+ aparece (comportamento silencioso).
"""

from __future__ import annotations

import functools
import logging
import os
import time
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import ParamSpec, TypeVar

_logger = logging.getLogger("chow")


@dataclass
class _State:
    verbose: bool = False
    t0: float = 0.0
    phases: list[tuple[str, float]] = field(
        default_factory=list,
    )  # (operação, duração própria)


_state = _State()


def setup_logging(verbose: bool) -> None:
    """Configura nível/formato e zera o relógio e o mapa de fases."""
    _state.verbose = verbose
    _state.t0 = time.monotonic()
    _state.phases = []
    level = logging.DEBUG if verbose else logging.WARNING
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)-7s %(message)s",
        datefmt="%H:%M:%S",
        force=True,
    )
    _logger.setLevel(level)


def timing(label: str) -> None:
    """Log com tempo ACUMULADO desde o startup (deixar explícito no rótulo)."""
    if _state.verbose:
        _logger.debug("%s — total +%.2fs", label, time.monotonic() - _state.t0)


@contextmanager
def operation(
    label: str,
    detail: str = "",
    detail_end: Callable[[], str] | None = None,
):
    """Context manager de operação: ▶ início + ✓ fim com DURAÇÃO PRÓPRIA.

    ``detail_end`` é avaliado no fim (ex.: contagens que só existem depois).
    Registra a fase para ``summary()``. Só em verbose; silêncio = no-op.
    """
    if not _state.verbose:
        yield
        return
    shown = f"{label} ({detail})" if detail else label
    _logger.debug("▶ %s", shown)
    t = time.monotonic()
    try:
        yield
    except Exception:
        _logger.debug("✗ %s falhou (+%.2fs)", shown, time.monotonic() - t)
        raise
    duration = time.monotonic() - t
    end_shown = f"{label} ({detail_end()})" if detail_end is not None else shown
    _logger.debug("✓ %s (+%.2fs)", end_shown, duration)
    _state.phases.append((shown, duration))


def summary() -> None:
    """Mapa final: quem gastou quanto (só em verbose)."""
    if not _state.verbose:
        return
    _logger.debug("── fases:")
    for name, duration in _state.phases:
        _logger.debug("· %s: %.2fs", name, duration)
    _logger.debug("· total: %.2fs", time.monotonic() - _state.t0)


_P = ParamSpec("_P")
_R = TypeVar("_R")


def logged(
    label: str,
    detail: Callable[..., str] | None = None,
) -> Callable[[Callable[_P, _R]], Callable[_P, _R]]:
    """Decorador de operação: configura o log, marca ▶ início e ✓ fim.

    ``detail`` é opcional e recebe os mesmos argumentos da função para
    montar a linha de contexto (ex.: contagens, modo de colheita).
    Configura o ``setup_logging`` com a flag/env ANTES de logar o início.
    """

    def deco(fn: Callable[_P, _R]) -> Callable[_P, _R]:
        @functools.wraps(fn)
        def wrapper(*args: _P.args, **kwargs: _P.kwargs) -> _R:
            first = args[0] if args else None
            verbose = (
                (isinstance(first, list) and "--verbose" in first)
                or getattr(first, "verbose", False)  # run_*(args namespace)
                or env_verbose()
            )
            setup_logging(bool(verbose))
            shown = label
            if detail is not None:
                shown = f"{label} ({detail(*args, **kwargs)})"
            if not _state.verbose:
                return fn(*args, **kwargs)
            _logger.debug("▶ %s", shown)
            t = time.monotonic()
            try:
                result = fn(*args, **kwargs)
            except Exception:
                _logger.debug(
                    "✗ %s falhou (+%.2fs)",
                    shown,
                    time.monotonic() - t,
                )
                raise
            _logger.debug("✓ %s (+%.2fs)", shown, time.monotonic() - t)
            return result

        return wrapper

    return deco


def env_verbose() -> bool:
    """CHOW_VERBOSE=1/true/yes liga o verbose pela env."""
    return os.environ.get("CHOW_VERBOSE", "") in ("1", "true", "yes")


def elapsed() -> float:
    """Segundos desde o startup (uso em mensagens finais)."""
    return time.monotonic() - _state.t0
