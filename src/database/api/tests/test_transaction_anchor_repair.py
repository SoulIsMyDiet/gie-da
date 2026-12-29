"""Testy naprawy czasu wejścia transakcji."""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock, patch

import mysql.connector
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import transaction_anchor_repair as repair  # noqa: E402
from transaction_anchor_repair_report import (  # noqa: E402
    TransactionState,
    build_report,
)
from transaction_start_time import resolve_signal_close_utc  # noqa: E402


def test_signal_close_is_one_minute_after_candle_open() -> None:
    """Zamknięcie świecy M1 przypada 60 s po jej otwarciu."""
    candle_open = datetime(2026, 1, 15, 12, 0, tzinfo=timezone.utc)

    assert resolve_signal_close_utc(int(candle_open.timestamp())) == datetime(
        2026, 1, 15, 12, 1, tzinfo=timezone.utc
    )
    assert resolve_signal_close_utc(None) is None
    with pytest.raises(ValueError):
        resolve_signal_close_utc(-1)


def test_report_counts_flips_and_reopened_transactions() -> None:
    """Raport liczy zmianę straty w zysk i transakcje, które się otworzyły."""
    before = {
        1: ("USD/MXN", TransactionState("closed", Decimal("-0.01"))),
        2: ("USD/MXN", TransactionState("closed", Decimal("0.02"))),
    }
    after = {
        1: ("USD/MXN", TransactionState("closed", Decimal("0.02"))),
        2: ("USD/MXN", TransactionState("in progress", None)),
    }

    report = build_report(before, after)

    assert report.loss_to_profit == 1
    assert report.profit_to_loss == 0
    assert report.no_longer_closed == 1
    assert report.saldo_after["USD/MXN"] == Decimal("0.02")


def test_only_signals_with_candle_open_payload_get_new_potential() -> None:
    """Sygnały z czasem zamknięcia w parametrach były liczone poprawnie."""
    candle_open = datetime(2026, 1, 15, 12, 0, tzinfo=timezone.utc)
    epoch = int(candle_open.timestamp())
    cursor = Mock()
    cursor.fetchall.return_value = [
        (1, '{"timestamp": "2026-01-15T12:00:00Z"}', epoch),
        (2, '{"timestamp": "2026-01-15T12:01:00Z"}', epoch),
        (3, "{}", epoch),
    ]

    assert repair.find_signals_with_open_time(cursor) == [1]


@pytest.mark.parametrize("execute", [False, True])
def test_dry_run_rolls_back_and_execute_commits(execute: bool) -> None:
    """Próba nigdy nie zapisuje zmian."""
    connection = Mock()
    with patch.object(
        repair, "find_affected_transaction_ids", return_value=[]
    ), patch.object(
        repair, "find_signals_with_open_time", return_value=[]
    ):
        repair.run_repair(connection, execute)

    assert connection.commit.called is execute
    assert connection.rollback.called is not execute


def test_database_error_rolls_back_whole_repair() -> None:
    """Błąd w trakcie naprawy nie zostawia częściowych wyników."""
    connection = Mock()
    with patch.object(
        repair,
        "find_affected_transaction_ids",
        side_effect=mysql.connector.Error("awaria"),
    ), pytest.raises(mysql.connector.Error):
        repair.run_repair(connection, True)

    connection.rollback.assert_called_once()
    connection.commit.assert_not_called()
