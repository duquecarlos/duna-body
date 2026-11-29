"""Two languages from day one: Spanish (Colombia) is the default; English is a full version.

Every word on screen comes from es.json / en.json. A missing key in English falls back to Spanish, and a key
missing in both shows the key itself (so it is noticed, never silently blank).
"""
from __future__ import annotations

import json
from datetime import date
from functools import lru_cache
from pathlib import Path

LANGS = ("es", "en")
DEFAULT = "es"
_DIR = Path(__file__).parent


def pick(accept_language: str | None) -> str:
    """The language to answer in, read from a raw Accept-Language header value -- for the one
    place that must pick a language before any person is resolved (SeguridadMiddleware's refusal
    page runs ahead of login). Only the first tag matters: "en-US,en;q=0.9" picks English;
    anything else, including no header at all, is DEFAULT."""
    if accept_language:
        first = accept_language.split(",", 1)[0].strip()
        if first.lower().startswith("en"):
            return "en"
    return DEFAULT


@lru_cache
def _table(lang: str) -> dict:
    return json.loads((_DIR / f"{lang}.json").read_text(encoding="utf-8"))


def capitalizar(s: str) -> str:
    """BODY-ENTRENO-BLOQUE-TIPO-1 ruling 9: upper-cases ONLY the first character -- never
    `.capitalize()` (lower-cases the rest too: "cuádriceps" -> "Cuádriceps" is fine, but
    "espalda alta" -> "Espalda alta" is what this must do, not "Espalda Alta", and a word
    `.capitalize()` would mangle like "deltoides_post" never goes through this unescaped anyway)
    and never `.title()` (would also upper-case a second word). Used wherever a catalogue string
    that is normally lowercase (meant to sit mid-sentence, like `cuerpo.grupo.*`) STARTS a line
    on its own instead -- the catalogue strings themselves stay lowercase, untouched."""
    return s[:1].upper() + s[1:] if s else s


class T:
    def __init__(self, lang: str):
        self.lang = lang if lang in LANGS else DEFAULT

    def __call__(self, key: str, **kw) -> str:
        val = _table(self.lang).get(key)
        if val is None:
            val = _table(DEFAULT).get(key, key)
        return val.format(**kw) if kw and isinstance(val, str) else val

    # ---- number and date formatting per language
    def num(self, v, decimals: int = 0) -> str:
        if v is None:
            return "—"
        s = f"{v:,.{decimals}f}"
        if self.lang == "es":  # 10.432 · 4,5
            s = s.replace(",", "\0").replace(".", ",").replace("\0", ".")
        return s

    def minutes(self, v) -> str:
        if v is None:
            return "—"
        h, m = divmod(int(round(v)), 60)
        return f"{h} h {m:02d}" if h else f"{m} min"

    def month_year(self, d: date) -> str:
        m = self("date.months")[d.month - 1]
        return f"{m[:1].upper()}{m[1:]} {d.year}"

    def long_date(self, d: date) -> str:
        return self("date.long", weekday=self("date.days")[d.weekday()], day=d.day,
                    month=self("date.months")[d.month - 1])
