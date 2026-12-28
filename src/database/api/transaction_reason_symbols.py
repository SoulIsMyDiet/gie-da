"""Obsługa symbolicznych uzasadnień AI zapisanych w decyzjach transakcji."""

from __future__ import annotations

import re
from typing import Any, Iterable

LEGACY_REASON_FILTER_VALUE = "__legacy_reason__"
SYMBOLIC_REASON_MIN_PROMPT_MAJOR = 1
SYMBOLIC_REASON_MIN_PROMPT_MINOR = 3

_REASON_SYMBOL_PATTERN = re.compile(r"^[A-Za-z0-9]{1,8}$")


def fetch_reason_symbol_catalog(cursor: Any) -> list[tuple[str, str]]:
    """Pobiera symbole i objaśnienia z tabeli słownikowej.

    Args:
        cursor: Kursor aktywnego połączenia MySQL.

    Returns:
        Pary (symbol, explanation) w kolejności symbolu.

    Raises:
        ValueError: Gdy tabela zawiera pustą lub nieprawidłową pozycję.
        mysql.connector.Error: Gdy odczyt tabeli się nie powiedzie.
    """
    cursor.execute(
        """
        SELECT symbol, explanation
        FROM verification_reason_symbols
        ORDER BY symbol
        """
    )
    catalog: list[tuple[str, str]] = []
    for symbol, explanation in cursor.fetchall():
        if (
            not isinstance(symbol, str)
            or not _REASON_SYMBOL_PATTERN.fullmatch(symbol)
            or not isinstance(explanation, str)
            or not explanation.strip()
        ):
            raise ValueError(
                "Katalog symboli uzasadnień zawiera nieprawidłową pozycję."
            )
        catalog.append((symbol, explanation))
    return catalog


def build_reason_symbol_pattern(symbols: Iterable[str]) -> str:
    """Buduje wzorzec rozpoznający kody jako osobne fragmenty tekstu.

    Args:
        symbols: Symbole pobrane z tabeli ``verification_reason_symbols``.

    Returns:
        Wzorzec MySQL dopasowujący dowolny z podanych symboli.

    Raises:
        ValueError: Gdy lista jest pusta albo zawiera błędny kod.
    """
    unique_symbols = set(symbols)
    if not unique_symbols or any(
        not isinstance(symbol, str)
        or not _REASON_SYMBOL_PATTERN.fullmatch(symbol)
        for symbol in unique_symbols
    ):
        raise ValueError("Katalog symboli uzasadnień jest pusty lub nieprawidłowy.")

    ordered_symbols = sorted(
        unique_symbols, key=lambda symbol: (-len(symbol), symbol)
    )
    symbol_group = "|".join(
        re.escape(symbol) for symbol in ordered_symbols
    )
    return (
        "(^|[^A-Za-z0-9])("
        + symbol_group
        + ")([^A-Za-z0-9]|$)"
    )


def extract_symbolic_reason_symbols(
    reason: Any, symbols: Iterable[str]
) -> list[str] | None:
    """Wyodrębnia kody zapisane w tekście, nie zmieniając ich treści.

    Args:
        reason: Wartość ``ai_decision_reason_msg`` zapisana dla decyzji AI.
        symbols: Symbole pobrane z tabeli ``verification_reason_symbols``.

    Returns:
        Kody w kolejności wystąpienia albo ``None``, jeśli nie znaleziono kodu.
    """
    if not isinstance(reason, str) or not reason.strip():
        return None

    unique_symbols = set(symbols)
    if not unique_symbols:
        return None
    if any(
        not isinstance(symbol, str)
        or not _REASON_SYMBOL_PATTERN.fullmatch(symbol)
        for symbol in unique_symbols
    ):
        raise ValueError("Katalog symboli uzasadnień zawiera nieprawidłowy kod.")

    ordered_symbols = sorted(
        unique_symbols, key=lambda symbol: (-len(symbol), symbol)
    )
    symbol_pattern = re.compile(
        r"(?<![A-Za-z0-9])(?:"
        + "|".join(re.escape(symbol) for symbol in ordered_symbols)
        + r")(?![A-Za-z0-9])"
    )
    extracted_symbols = [
        match.group(0) for match in symbol_pattern.finditer(reason)
    ]
    return extracted_symbols or None


def is_symbolic_reason_prompt_version(
    major_version: Any, minor_version: Any
) -> bool:
    """Sprawdza, czy odpowiedź pochodzi z wersji promptu 1.3 lub nowszej.

    Args:
        major_version: Główna część wersji promptu z bazy.
        minor_version: Podrzędna część wersji promptu z bazy.

    Returns:
        ``True`` tylko dla poprawnej wersji nie starszej niż 1.3.
    """
    if (
        isinstance(major_version, bool)
        or not isinstance(major_version, int)
        or isinstance(minor_version, bool)
        or not isinstance(minor_version, int)
    ):
        return False
    return (major_version, minor_version) >= (
        SYMBOLIC_REASON_MIN_PROMPT_MAJOR,
        SYMBOLIC_REASON_MIN_PROMPT_MINOR,
    )
