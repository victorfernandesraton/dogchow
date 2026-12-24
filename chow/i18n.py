# SPDX-License-Identifier: GPL-3.0-or-later
"""Suporte de i18n via gettext (stdlib).

Strings-fonte são em inglês (msgid); traduções vivem em:

    chow/locale/<locale>/LC_MESSAGES/chow.mo

compiladas de ``chow.po`` com ``msgfmt``. Idioma: ``--lang auto|pt|en``
(auto = locale do sistema).
"""

from __future__ import annotations

import gettext
import locale
import os
from pathlib import Path

LOCALE_DIR = Path(__file__).resolve().parent / "locale"
_DOMAIN = "chow"


class _I18nState:
    """Estado do gettext (sem `global` — PLW0603)."""

    translation: gettext.NullTranslations | gettext.GNUTranslations = (
        gettext.NullTranslations()
    )
    current = "en"


_state = _I18nState()


def _detect() -> str:
    """Locale do sistema → código suportado (pt_BR ou en)."""
    for var in ("LC_ALL", "LC_MESSAGES", "LANG"):
        v = os.environ.get(var)
        if v:
            v = v.lower()
            if v.startswith("pt"):
                return "pt_BR"
            if v.startswith("en"):
                return "en"
    try:
        loc = locale.getlocale()[0] or ""
    except (ValueError, TypeError):
        loc = ""
    if loc.startswith("pt"):
        return "pt_BR"
    return "en"


def resolve_lang(lang: str | None) -> str:
    if lang in (None, "auto"):
        return _detect()
    return {"pt": "pt_BR", "en": "en"}.get(lang, lang)


def set_lang(lang: str | None = "auto") -> str:
    """Instala a tradução para o idioma pedido; retorna o código resolvido."""
    code = resolve_lang(lang)
    _state.current = "pt" if code.startswith("pt") else "en"
    _state.translation = gettext.translation(
        _DOMAIN,
        localedir=str(LOCALE_DIR),
        languages=[code],
        fallback=True,
    )
    return code


def current_lang() -> str:
    """Idioma curto atual ("pt" | "en") — para metadados bilíngues do TOML."""
    return _state.current


def _(msgid: str) -> str:
    return _state.translation.gettext(msgid)
