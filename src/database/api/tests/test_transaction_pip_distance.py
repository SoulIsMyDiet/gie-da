"""Sprawdza odległości TP / SL / TP-SL i ich obecność w raporcie transakcji."""

from __future__ import annotations

import os
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

os.environ.setdefault("MYSQL_HOST", "localhost")
os.environ.setdefault("MYSQL_USER", "test")
os.environ.setdefault("MYSQL_PASSWORD", "test")
os.environ.setdefault("MYSQL_DATABASE", "test")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app  # noqa: E402
from transaction_pip_distance import (  # noqa: E402
    TP_SL_DISTANCE_COLUMN_KEY,
    calculate_price_distances,
    format_raw_price_distances,
)


@pytest.mark.parametrize(
    ("product", "entry", "take_profit", "stop_loss", "expected"),
    [
        # LONG: TP nad ceną wejścia, SL pod nią.
        ("EUR/USD", "1.1000", "1.1020", "1.0990", "20 / 10 / 30 pips"),
        # SHORT: TP pod ceną wejścia, SL nad nią.
        ("EUR/USD", "1.1000", "1.0980", "1.1010", "20 / 10 / 30 pips"),
        ("USD/JPY", "150.00", "150.25", "149.90", "25 / 10 / 35 pips"),
        ("USD/MXN", "17.0000", "17.0030", "16.9985", "30 / 15 / 45 pips"),
        ("GER30", "18000.0", "18020.5", "17990.0", "20.5 / 10 / 30.5 pkt"),
        ("ES", "5000.00", "5010.00", "4995.00", "10 / 5 / 15 pkt"),
        ("XAU/USD", "2500.00", "2504.50", "2498.00", "4.5 / 2 / 6.5 USD"),
        # Oba poziomy po tej samej stronie: TP-SL nie jest sumą.
        ("EUR/USD", "1.1000", "1.1020", "1.1010", "20 / 10 / 10 pips"),
        # Poziomy odwrócone względem kierunku nadal dają odległości bezwzględne.
        ("EUR/USD", "1.1000", "1.0990", "1.1020", "10 / 20 / 30 pips"),
    ],
)
def test_distances_use_instrument_specific_units(
    product: str, entry: str, take_profit: str, stop_loss: str, expected: str
) -> None:
    """Liczy odległości w jednostce właściwej dla instrumentu."""
    raw_value = f"{product}|{entry}|{take_profit}|{stop_loss}"

    assert format_raw_price_distances(raw_value) == expected


def test_distance_values_come_from_actual_tp_and_sl_prices() -> None:
    """TP-SL jest liczone z cen, a nie jako suma TP i SL."""
    distances = calculate_price_distances(
        "EUR/USD", "1.1000", "1.1020", "1.1010"
    )

    assert distances is not None
    assert distances.take_profit == Decimal("20")
    assert distances.stop_loss == Decimal("10")
    assert distances.take_profit_to_stop_loss == Decimal("10")


@pytest.mark.parametrize(
    "raw_value",
    [
        None,
        "",
        "EUR/USD||1.1020|1.0990",
        "EUR/USD|1.1000||1.0990",
        "EUR/USD|1.1000|1.1020|",
        "UNKNOWN|1.1000|1.1020|1.0990",
        "|1.1000|1.1020|1.0990",
        "EUR/USD|0|1.1020|1.0990",
        "EUR/USD|abc|1.1020|1.0990",
        "EUR/USD|NaN|1.1020|1.0990",
        "EUR/USD|1.1000|1.1020",
    ],
)
def test_missing_or_invalid_data_shows_dash(raw_value: str | None) -> None:
    """Brak ceny, nieznany instrument lub błędny format nie tworzą liczb."""
    assert format_raw_price_distances(raw_value) == "-"


def test_report_is_one_column_and_formats_cells_from_raw_prices() -> None:
    """Repozytorium zwraca jedną komórkę z trzema wartościami i myślnik."""
    repository = app.MarketDataRepository.__new__(app.MarketDataRepository)
    repository.database_settings = {}
    connection = Mock()
    cursor = Mock()
    connection.cursor.return_value = cursor
    cursor.fetchall.return_value = [
        ("EUR/USD|1.1000000000|1.1020000000|1.0990000000", 2),
        ("EUR/USD||1.1020000000|1.0990000000", 2),
    ]

    with patch("app.mysql.connector.connect", return_value=connection):
        rows, summary, _has_next_page, _page_count = (
            repository.fetch_transaction_report_page(
                date(2026, 11, 1),
                date(2026, 11, 2),
                0,
                [TP_SL_DISTANCE_COLUMN_KEY],
                {},
            )
        )

    assert rows == [["20 / 10 / 30 pips"], ["-"]]
    assert summary[0] == ""


def test_tp_sl_column_reserves_width_and_has_no_filters() -> None:
    """Kolumna rezerwuje 8 ćwiartek szerokości i nie ma własnego filtra."""
    definition = app.TRANSACTION_REPORT_COLUMNS[TP_SL_DISTANCE_COLUMN_KEY]

    assert definition["weight"] == 8
    assert definition["summary"] is None
    assert definition["filter"] == "none"


def test_legacy_option_label_mentions_twelve_data_without_changing_key() -> None:
    """Zmienia tylko etykietę Legacy; klucz i etykieta starego DAX 40 bez zmian."""
    options = dict(app.TRANSACTION_REPORT_STATIC_OPTIONS["signal_era"])

    assert options["legacy"] == "Legacy (12 Data)"
    assert options["old_dax40"] == "Stare DAX 40"
