"""Testy szczegółów transakcji: repozytorium, serializer TSV i endpointy."""

from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.parse import unquote

import mysql.connector
import pytest

os.environ.setdefault("MYSQL_HOST", "localhost")
os.environ.setdefault("MYSQL_USER", "test")
os.environ.setdefault("MYSQL_PASSWORD", "test")
os.environ.setdefault("MYSQL_DATABASE", "test")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from transaction_details_repository import (  # noqa: E402
    CHART_MAX_WINDOW_MINUTES,
    TransactionDetailsData,
    TransactionDetailsRepository,
    calculate_chart_window,
)
from transaction_details_serializer import (  # noqa: E402
    derive_original_exit_reason,
    serialize_transaction_details,
)

OPENED = datetime(2025, 3, 3, 10, 0, 0)
CLOSED = datetime(2025, 3, 3, 10, 5, 0)


def make_transaction(**overrides):
    """Buduje słownik transakcji taki, jak zwraca repozytorium."""
    transaction = {
        "transaction_id": 9, "signal_id": 5, "verifier_id": "gemini",
        "mode": "moderate", "signal_status": "long",
        "ai_decision_status": "long", "open_price": Decimal("100.0000000000"),
        "stop_loss_price": Decimal("99.0000000000"),
        "take_profit_price": Decimal("102.0000000000"),
        "true_spread": Decimal("0.2000000000"), "time_to_open": 0,
        "time_from_open_to_close": 5, "transaction_status": "closed",
        "transaction_saldo": Decimal("1.8"),
        "transaction_100zl_deal": Decimal("5.5"),
        "signal_close_utc": OPENED, "calculation_start_utc": None,
        "opened_at_utc": OPENED, "closed_at_utc": CLOSED,
        "signal_datetime": datetime(2025, 3, 3, 11, 0, 0),
        "product": "GER30", "signal_price": Decimal("100"),
        "signal_direction": "long", "algorithm_name": "algo",
        "signal_parameters": '{"rsi": 30}', "signal_ai_decision": None,
        "candles_count": 60, "source_timestamp": None,
        "signal_legacy_transaction_id": None,
        "potential_signal_id": 5, "potential_calculated": 1,
        "potential_saldo_10": None, "potential_saldo_20": Decimal("3.5"),
        "potential_average_20": None, "potential_best_candle_20": 4,
        "potential_deal_20": Decimal("10"), "potential_saldo_60": None,
        "potential_average_60": None, "potential_best_candle_60": None,
        "potential_deal_60": None, "potential_average_spread": Decimal("0.2"),
        "algorithm_prompt": None,
    }
    transaction.update(overrides)
    return transaction


def make_candle(minute_offset, high, low, base=OPENED):
    """Buduje świecę M1 (bez bid/ask) o podanym przesunięciu w minutach."""
    return {
        "candle_open_utc": base + timedelta(minutes=minute_offset),
        "open": Decimal("100"), "high": Decimal(str(high)),
        "low": Decimal(str(low)), "close": Decimal("100"),
        "bid": None, "ask": None,
    }


def make_decision(decision_id, transaction_id, version, decision, **overrides):
    """Buduje słownik decyzji AI."""
    row = {
        "decision_id": decision_id, "transaction_id": transaction_id,
        "version": version, "provider_id": "gemini", "model_id": "m1",
        "ai_name": "Gemini", "ai_decision": decision, "ai_pts": 70,
        "mode": "moderate", "verified_at_utc": OPENED,
        "ai_decision_reason_msg": "Powód", "ai_after_tramsaction_msg": None,
        "major_version": 1, "minor_version": 2, "ai_response": "{}",
        "open_price": Decimal("100"), "take_profit_price": Decimal("102"),
        "stop_loss_price": Decimal("99"), "ai_decision_status": "long",
        "transaction_status": "closed",
    }
    row.update(overrides)
    return row


def parse(text):
    """Dekoduje odpowiedź TSV do słownika KV i list pozostałych linii."""
    kv, others = {}, {}
    for line in text.split("\n"):
        fields = [unquote(field) for field in line.split("\t")]
        if fields[0] == "KV":
            kv[fields[1]] = fields[2]
        else:
            others.setdefault(fields[0], []).append(fields[1:])
    return kv, others


def test_serializer_closed_take_profit_long():
    data = TransactionDetailsData(
        transaction=make_transaction(),
        candles=[make_candle(0, 101, 99.5), make_candle(4, 102.5, 100)],
    )
    kv, others = parse(serialize_transaction_details(data))
    assert kv["derived_exit_reason"] == "take_profit"
    assert kv["derived_close_price"] == "102"
    assert kv["distance_unit"] == "pkt"
    assert kv["distance_tp"] == "2" and kv["distance_sl"] == "1"
    assert kv["distance_tp_sl"] == "3"
    assert kv["potential_profit"] == "1.8"
    assert kv["potential_loss"] == "-1.2"
    assert len(others["CND"]) == 2


def test_serializer_short_stop_loss_and_conflict_prefers_stop_loss():
    transaction = make_transaction(
        ai_decision_status="short",
        stop_loss_price=Decimal("101"), take_profit_price=Decimal("98"),
    )
    data = TransactionDetailsData(
        transaction=transaction,
        candles=[make_candle(4, 101.5, 97.5)],
    )
    assert derive_original_exit_reason(data) == "stop_loss"
    kv, _ = parse(serialize_transaction_details(data))
    assert kv["derived_close_price"] == "101"
    assert kv["potential_profit"] == "1.8"


@pytest.mark.parametrize("status", ["awaiting", "in progress", "canceled"])
def test_serializer_not_closed_has_no_exit_and_missing_is_empty(status):
    transaction = make_transaction(
        transaction_status=status, closed_at_utc=None,
        transaction_saldo=None, transaction_100zl_deal=None,
        time_from_open_to_close=None,
    )
    kv, _ = parse(serialize_transaction_details(
        TransactionDetailsData(transaction=transaction)
    ))
    assert kv["status"] == status
    assert kv["derived_exit_reason"] == ""
    assert kv["saldo"] == "" and kv["closed_epoch"] == ""
    assert kv["candle_count"] == "0"


def test_serializer_missing_exit_candle_gives_unknown_reason():
    data = TransactionDetailsData(
        transaction=make_transaction(), candles=[make_candle(0, 101, 99.5)]
    )
    assert derive_original_exit_reason(data) is None


def test_serializer_missing_potential_omits_keys_instead_of_zero():
    transaction = make_transaction(potential_signal_id=None)
    kv, _ = parse(serialize_transaction_details(
        TransactionDetailsData(transaction=transaction)
    ))
    assert not any(key.startswith("pot_") for key in kv)


def test_serializer_null_potential_values_are_empty_not_zero():
    kv, _ = parse(serialize_transaction_details(
        TransactionDetailsData(transaction=make_transaction())
    ))
    assert kv["pot_saldo_60"] == "" and kv["pot_saldo_20"] == "3.5"


def test_serializer_multiple_ai_decisions_marks_used_one():
    decisions = [
        make_decision(1, 9, 1, "decline"),
        make_decision(2, 9, 2, "accept"),
        make_decision(3, 10, 1, "accept", ai_name="Inny"),
    ]
    _, others = parse(serialize_transaction_details(
        TransactionDetailsData(transaction=make_transaction(), ai_decisions=decisions)
    ))
    used_flags = [row[-1] for row in others["AI"]]
    assert used_flags == ["0", "1", "0"]
    assert others["AI"][0][11] == "1.2"


def test_serializer_variants_and_siblings():
    variants = [{
        "variant_type": "safe", "tp_change_percent": Decimal("-10"),
        "sl_change_percent": Decimal("-10"),
        "take_profit_price": Decimal("101.8"),
        "stop_loss_price": Decimal("99.1"), "simulation_status": "closed",
        "status_reason": None, "exit_reason": "take_profit",
        "same_candle_conflict": 0, "time_from_open_to_close": 3,
        "transaction_saldo": Decimal("1.6"),
        "transaction_100zl_deal": Decimal("4"), "closed_at_utc": CLOSED,
        "rules_version": 1, "calculated_at_utc": CLOSED,
    }]
    siblings = [
        {"transaction_id": 9, "verifier_id": "g", "mode": "moderate",
         "ai_decision_status": "long", "transaction_status": "closed"},
        {"transaction_id": 10, "verifier_id": "g", "mode": "aggressive",
         "ai_decision_status": "short", "transaction_status": "awaiting"},
    ]
    _, others = parse(serialize_transaction_details(TransactionDetailsData(
        transaction=make_transaction(), variants=variants,
        sibling_transactions=siblings,
    )))
    assert [row[0] for row in others["VAR"]] == ["original", "safe"]
    assert [row[-1] for row in others["SIB"]] == ["1", "0"]


def test_chart_window_is_bounded_and_covers_transaction():
    start, end = calculate_chart_window(make_transaction())
    assert start == OPENED - timedelta(minutes=30)
    assert end == CLOSED + timedelta(minutes=15)
    very_long = make_transaction(closed_at_utc=OPENED + timedelta(days=30))
    start, end = calculate_chart_window(very_long)
    assert end - start == timedelta(minutes=CHART_MAX_WINDOW_MINUTES)


def test_chart_window_without_timestamps_raises():
    transaction = make_transaction(
        signal_close_utc=None, opened_at_utc=None, closed_at_utc=None
    )
    with pytest.raises(ValueError):
        calculate_chart_window(transaction)


class FakeCursor:
    """Kursor zwracający kolejne zaplanowane wyniki i zliczający zapytania."""

    def __init__(self, results):
        self.results = list(results)
        self.queries = []
        self.description = []
        self._rows = []

    def execute(self, query, params=()):
        self.queries.append((query, params))
        columns, rows = self.results.pop(0)
        self.description = [(name,) for name in columns]
        self._rows = rows

    def fetchall(self):
        return self._rows

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def close(self):
        pass


def run_fetch(results):
    cursor = FakeCursor(results)
    connection = Mock()
    connection.cursor.return_value = cursor
    with patch(
        "transaction_details_repository.mysql.connector.connect",
        return_value=connection,
    ):
        data = TransactionDetailsRepository({}).fetch(9)
    return data, cursor


def test_repository_unknown_transaction_returns_none_after_single_query():
    data, cursor = run_fetch([(["transaction_id"], [])])
    assert data is None
    assert len(cursor.queries) == 1


def test_repository_query_count_does_not_depend_on_related_rows():
    transaction = make_transaction()
    names = list(transaction)
    many = [(1,)] * 50
    results = [
        (names, [tuple(transaction.values())]),
        (["prompt"], [("Prompt",)]),
        (["transaction_id"], many),
        (["decision_id"], many),
        (["variant_type"], many),
        (["status"], []),
        (["attempt_number"], many),
        (["candle_open_utc"], many),
    ]
    data, cursor = run_fetch(results)
    assert len(cursor.queries) == 8
    assert data.transaction["algorithm_prompt"] == "Prompt"
    candle_params = cursor.queries[-1][1]
    assert candle_params[0] == "GER30"
    assert candle_params[-1] <= 2000


def test_endpoint_returns_404_for_missing_transaction():
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(
            repository=SimpleNamespace(database_settings={})
        ))
    )
    with patch.object(app.TransactionDetailsRepository, "fetch", return_value=None):
        with pytest.raises(HTTPException) as error:
            app.transaction_details(request, 123)
    assert error.value.status_code == 404


def test_endpoint_rejects_non_positive_id_and_maps_database_error():
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(
            repository=SimpleNamespace(database_settings={})
        ))
    )
    with pytest.raises(HTTPException) as error:
        app.transaction_details(request, 0)
    assert error.value.status_code == 422
    with patch.object(
        app.TransactionDetailsRepository, "fetch",
        side_effect=mysql.connector.Error("boom"),
    ):
        with pytest.raises(HTTPException) as error:
            app.transaction_details(request, 5)
    assert error.value.status_code == 503


def test_endpoint_returns_tsv_for_existing_transaction():
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(
            repository=SimpleNamespace(database_settings={})
        ))
    )
    data = TransactionDetailsData(transaction=make_transaction())
    with patch.object(app.TransactionDetailsRepository, "fetch", return_value=data):
        response = app.transaction_details(request, 9)
    kv, _ = parse(response.body.decode("utf-8"))
    assert kv["transaction_id"] == "9" and kv["signal_id"] == "5"


def test_signal_transactions_endpoint_lists_all_related_transactions():
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(
            repository=SimpleNamespace(database_settings={})
        ))
    )
    rows = [
        {"transaction_id": 9, "verifier_id": "g", "mode": "moderate",
         "ai_decision_status": "long", "transaction_status": "closed"},
        {"transaction_id": 12, "verifier_id": "g", "mode": "aggressive",
         "ai_decision_status": "short", "transaction_status": "awaiting"},
    ]
    with patch.object(
        app.TransactionDetailsRepository, "fetch_signal_transactions",
        return_value=rows,
    ):
        response = app.signal_transactions(request, 5)
    lines = response.body.decode("utf-8").split("\n")
    assert [line.split("\t")[0] for line in lines] == ["9", "12"]
