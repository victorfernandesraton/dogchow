# SPDX-License-Identifier: GPL-3.0-or-later
"""Log da tool via ``logging`` (stdlib).

``--verbose`` (ou env ``CHOW_VERBOSE=1``) liga DEBUG com tempos acumulados
desde o startup; sem ele, só WARNING+ aparece (comportamento silencioso).
"""

from __future__ import annotations

import logging
import time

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
    """Log de operação com tempo acumulado desde o startup (só em verbose)."""
    if _state.verbose:
        _logger.debug("%s (+%.2fs)", label, time.monotonic() - _state.t0)


def elapsed() -> float:
    """Segundos desde o startup (uso em mensagens finais)."""
    return time.monotonic() - _state.t0
