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
_translation: gettext.NullTranslations | gettext.GNUTranslations = (
    gettext.NullTranslations()
)
_current = "en"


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
    global _translation
    code = resolve_lang(lang)
    global _current
    _current = "pt" if code.startswith("pt") else "en"
    _translation = gettext.translation(
        _DOMAIN, localedir=str(LOCALE_DIR), languages=[code], fallback=True
    )
    return code


def current_lang() -> str:
    """Idioma curto atual ("pt" | "en") — para metadados bilíngues do TOML."""
    return _current


def _(msgid: str) -> str:
    if _translation is None:
        set_lang()
    return _translation.gettext(msgid)
