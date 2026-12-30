"""Strona wyświetlana w przeglądarce po powrocie z logowania cTrader."""

# Front
from __future__ import annotations

import html


def render_callback_page(title: str, message: str) -> str:
    """Buduje prostą stronę HTML z wynikiem autoryzacji.

    Args:
        title: Nagłówek strony.
        message: Wyjaśnienie dla użytkownika.

    Returns:
        Kompletny dokument HTML z bezpiecznie zakodowanym tekstem.
    """
    return (
        '<!doctype html><html lang="pl"><head><meta charset="utf-8">'
        f"<title>{html.escape(title)}</title></head>"
        '<body style="font-family:sans-serif;margin:3rem">'
        f"<h1>{html.escape(title)}</h1><p>{html.escape(message)}</p>"
        "</body></html>"
    )
