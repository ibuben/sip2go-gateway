from __future__ import annotations
from typing import Any

import json
from pathlib import Path

from starlette.requests import Request

LOCALE_COOKIE = "sip2go_lang"
SUPPORTED = frozenset({"en", "ru"})
_DEFAULT_LANG = "en"
_LOCALES_DIR = Path(__file__).parent / "locales"
_CATALOGS: dict[str, dict[str, str]] = {}


def _load_catalogs() -> None:
    if _CATALOGS:
        return
    for lang in SUPPORTED:
        path = _LOCALES_DIR / f"{lang}.json"
        with path.open(encoding="utf-8") as handle:
            _CATALOGS[lang] = json.load(handle)


def locale_choice(request: Request) -> str:
    raw = (request.cookies.get(LOCALE_COOKIE) or "").strip().lower()
    if raw in {"", "system"}:
        return "system"
    if raw in SUPPORTED:
        return raw
    return "system"


def resolve_locale(request: Request) -> str:
    choice = locale_choice(request)
    if choice in SUPPORTED:
        return choice
    return _DEFAULT_LANG


def translate(lang: str, key: str, **kwargs: Any) -> str:
    _load_catalogs()
    catalog = _CATALOGS.get(lang, _CATALOGS[_DEFAULT_LANG])
    fallback = _CATALOGS[_DEFAULT_LANG]
    text = catalog.get(key) or fallback.get(key) or key
    if kwargs:
        return text.format(**kwargs)
    return text


def js_catalog(lang: str) -> dict[str, str]:
    _load_catalogs()
    catalog = _CATALOGS.get(lang, _CATALOGS[_DEFAULT_LANG])
    prefixes = ("js.", "toast.", "errors.", "modal.")
    return {key: value for key, value in catalog.items() if key.startswith(prefixes)}


def template_context(request: Request) -> dict[str, Any]:
    lang = resolve_locale(request)
    choice = locale_choice(request)

    def t(key: str, **kwargs: Any) -> str:
        return translate(lang, key, **kwargs)

    return {
        "lang": lang,
        "locale_choice": choice,
        "t": t,
        "i18n_js": js_catalog(lang),
        "i18n_js_json": json.dumps(js_catalog(lang), ensure_ascii=False),
    }
