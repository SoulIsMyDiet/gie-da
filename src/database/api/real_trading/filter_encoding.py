"""Kodowanie filtrów rzeczywistego handlu do formatu TSV dla klienta C++."""

# Backend
from __future__ import annotations

from typing import Any, Dict
from urllib.parse import quote


def encode_filter_row(filter_row: Dict[str, Any]) -> str:
    """Koduje filtr jako wiersz TSV czytany przez widok C++.

    Kolumny: id, aktywny (0/1), ważność [s], kwota PLN, nazwa, kryteria.
    Kryteria mają postać ``kolumna=wartość|wartość;kolumna=wartość``;
    każdy fragment jest kodowany procentowo, aby separatory były bezpieczne.

    :param filter_row: Słownik zwracany przez ``list_filters``.
    :return: Jeden wiersz TSV bez znaku końca linii.
    """
    criteria = ";".join(
        f"{quote(column, safe='')}="
        + "|".join(quote(value, safe="") for value in values)
        for column, values in filter_row["filters"].items()
    )
    return "\t".join((
        str(filter_row["id"]),
        "1" if filter_row["is_active"] else "0",
        str(filter_row["max_signal_age_seconds"]),
        filter_row["default_amount_pln"],
        quote(filter_row["name"], safe=""),
        criteria,
    ))
