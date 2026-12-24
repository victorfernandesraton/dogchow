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
from typing import ParamSpec, TypeVar

_logger = logging.getLogger("chow")


class _State:
    verbose = False
    t0: float = 0.0


_state = _State()


def setup_logging(verbose: bool) -> None:
    """Configura nível/formato e zera o relógio do verbose."""
    _state.verbose = verbose
    _state.t0 = time.monotonic()
    level = logging.DEBUG if verbose else logging.WARNING
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)-7s %(message)s",
        datefmt="%H:%M:%S",
        force=True,
    )
    _logger.setLevel(level)
    if verbose:
        _logger.debug("startup")


def timing(label: str) -> None:
    """Log com tempo acumulado desde o startup (só em verbose)."""
    if _state.verbose:
        _logger.debug("%s (+%.2fs)", label, time.monotonic() - _state.t0)


@contextmanager
def operation(label: str, detail: str = ""):
    """Context manager de operação: ▶ início + ✓ fim com duração.

    Só em verbose; em silêncio é um no-op transparente.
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
    _logger.debug("✓ %s (+%.2fs)", shown, time.monotonic() - t)


_P = ParamSpec("_P")
_R = TypeVar("_R")


def logged(
    label: str, detail: Callable[..., str] | None = None,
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
                _logger.debug("✗ %s falhou (+%.2fs)", shown,
                              time.monotonic() - t)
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
