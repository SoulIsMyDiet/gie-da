"""Testy logiki modułu rzeczywistego handlu (bez prawdziwej bazy danych)."""

from __future__ import annotations

import sys
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from real_trading.filter_repository import (  # noqa: E402
    RealTradeFilterRepository,
)
from real_trading.proposal_matcher import (  # noqa: E402
    RealTradeProposalMatcher,
    compute_level_distances,
)
from real_trading.proposal_repository import (  # noqa: E402
    RealTradeProposalRepository,
)


def _fake_cursor_scope(cursor):
    """Zwraca zamiennik ``database_cursor`` oddający podany kursor."""

    @contextmanager
    def scope(_settings):
        yield MagicMock(), cursor

    return scope


def test_distances_long_and_short():
    assert compute_level_distances(
        "long", Decimal("100"), Decimal("102"), Decimal("99")
    ) == (Decimal("2"), Decimal("1"))
    assert compute_level_distances(
        "short", Decimal("100"), Decimal("98"), Decimal("101")
    ) == (Decimal("2"), Decimal("1"))


def test_distances_wrong_side_are_not_positive():
    tp, sl = compute_level_distances(
        "long", Decimal("100"), Decimal("99"), Decimal("101")
    )
    assert tp < 0 and sl < 0


def test_distances_unknown_direction():
    with pytest.raises(ValueError):
        compute_level_distances("none", Decimal(1), Decimal(1), Decimal(1))


def _candidate(direction="long", take_profit="102", stop_loss="99"):
    return (
        7, 70, "GER30", direction, "Algo", "2026-01-01 10:00:00", "100",
        take_profit, stop_loss, "AI", "accept", 1, 2,
    )


def test_insert_valid_proposal_logs_event():
    cursor = MagicMock(rowcount=1, lastrowid=5)
    created = RealTradeProposalMatcher._insert_proposal(
        cursor, {"id": 1, "default_amount_pln": "10",
                 "max_signal_age_seconds": 300}, _candidate()
    )
    assert created is True
    insert_values = cursor.execute.call_args_list[0][0][1]
    assert insert_values[3] == "proposed"
    assert insert_values[9] == "1.2"
    assert cursor.execute.call_count == 2


def test_insert_invalid_levels_is_rejected():
    cursor = MagicMock(rowcount=1, lastrowid=5)
    RealTradeProposalMatcher._insert_proposal(
        cursor, {"id": 1, "default_amount_pln": "10",
                 "max_signal_age_seconds": 300},
        _candidate(take_profit="99", stop_loss="101"),
    )
    assert cursor.execute.call_args_list[0][0][1][3] == "rejected"


def test_duplicate_signal_creates_nothing():
    cursor = MagicMock(rowcount=0)
    created = RealTradeProposalMatcher._insert_proposal(
        cursor, {"id": 1, "default_amount_pln": "10",
                 "max_signal_age_seconds": 300}, _candidate()
    )
    assert created is False
    assert cursor.execute.call_count == 1


def test_query_uses_baseline_age_and_filter_values():
    cursor = MagicMock(rowcount=0)
    cursor.fetchall.return_value = []
    matcher = RealTradeProposalMatcher(
        {}, MagicMock(), "FROM signals AS s",
        lambda filters: (["s.product IN (%s)"], ["GER30"]),
    )
    active_filter = {"id": 1, "baseline_signal_id": 500,
                     "max_signal_age_seconds": 120,
                     "default_amount_pln": "10",
                     "filters": {"product": ["GER30"]}}
    with patch("real_trading.proposal_matcher.database_cursor",
               _fake_cursor_scope(cursor)):
        matcher._create_for_filter(active_filter, ["s.product IN (%s)"],
                                   ["GER30"])
    sql, values = cursor.execute.call_args[0]
    assert "s.id > %s" in sql and "NOT EXISTS" in sql
    assert values[:3] == (500, 120, "GER30")


def test_empty_filter_is_rejected():
    repository = RealTradeFilterRepository({}, lambda filters: None)
    with pytest.raises(ValueError):
        repository._prepare_filters({"product": []})


def test_invalid_filter_value_is_rejected_by_shared_validator():
    def validator(_filters):
        raise ValueError("Nieprawidłowa wartość filtra: product.")

    repository = RealTradeFilterRepository({}, validator)
    with pytest.raises(ValueError):
        repository._prepare_filters({"product": ["X"]})


def test_settings_validation():
    validate = RealTradeFilterRepository._validate_settings
    assert validate(" Nazwa ", 300, Decimal("10")) == "Nazwa"
    with pytest.raises(ValueError):
        validate("", 300, Decimal("10"))
    with pytest.raises(ValueError):
        validate("A", 5, Decimal("10"))
    with pytest.raises(ValueError):
        validate("A", 300, Decimal("0"))


def test_second_claim_is_refused():
    cursor = MagicMock()
    cursor.rowcount = 1
    repository = RealTradeProposalRepository({})
    with patch("real_trading.proposal_repository.database_cursor",
               _fake_cursor_scope(cursor)):
        assert repository.claim_for_approval(1, Decimal("10")) is True
        cursor.rowcount = 0
        assert repository.claim_for_approval(1, Decimal("10")) is False


def test_encode_filter_row_koduje_separatory():
    from real_trading.filter_encoding import encode_filter_row

    line = encode_filter_row({
        'id': 3, 'is_active': True, 'max_signal_age_seconds': 300,
        'default_amount_pln': '10.00', 'name': 'A|b;c',
        'filters': {'product': ['GER30', 'a|b'], 'ai_decision': ['buy']},
    })
    assert line == (
        '3\t1\t300\t10.00\tA%7Cb%3Bc\t'
        'product=GER30|a%7Cb;ai_decision=buy'
    )


def test_encode_proposal_row_brak_danych_to_pusty_tekst():
    from real_trading.proposal_encoding import (
        PROPOSAL_TSV_COLUMNS, encode_proposal_row,
    )

    proposal = {column: "1" for column in PROPOSAL_TSV_COLUMNS}
    proposal.update(
        amount_pln=None, ai_name=None, algorithm_name="A\tB",
    )
    fields = encode_proposal_row(proposal, "10.00").split("\t")
    assert len(fields) == len(PROPOSAL_TSV_COLUMNS)
    assert fields[PROPOSAL_TSV_COLUMNS.index("amount_pln")] == "10.00"
    assert fields[PROPOSAL_TSV_COLUMNS.index("ai_name")] == ""
    assert fields[PROPOSAL_TSV_COLUMNS.index("algorithm_name")] == "A%09B"


def test_endpoint_pending_table_zwraca_propozycje():
    """Regresja: endpoint nie może kończyć się błędem 500, gdy istnieje propozycja."""
    pytest.importorskip("fastapi")
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from real_trading.proposal_encoding import PROPOSAL_TSV_COLUMNS
    from real_trading.routes import router

    proposal = {column: "1" for column in PROPOSAL_TSV_COLUMNS}
    proposal["filter_id"] = 1
    application = FastAPI()
    application.include_router(router)
    application.state.real_trade_proposals = MagicMock()
    application.state.real_trade_proposals.list_unpresented.return_value = [
        proposal
    ]
    application.state.real_trade_filters = MagicMock()
    application.state.real_trade_filters.list_filters.return_value = [
        {"id": 1, "default_amount_pln": "5.00"}
    ]

    response = TestClient(application).get(
        "/api/real-trading/proposals/pending/table"
    )

    assert response.status_code == 200
    assert len(response.text.split("\t")) == len(PROPOSAL_TSV_COLUMNS)


def _sqlite_signals():
    """Tworzy w pamięci tabelę sygnałów do sprawdzania warunków filtra."""
    import sqlite3

    connection = sqlite3.connect(":memory:")
    connection.execute(
        "CREATE TABLE s (id INTEGER, product TEXT, direction TEXT, "
        "algorithm_name TEXT, signal_status TEXT)"
    )
    rows = [
        (1, "EUR/USD", "long", "ChatGPT", "long"),
        (2, "USD/JPY", "short", "ChatGPT", "short"),
        (3, "USD/JPY", "short", "Grok", "short"),
        (4, "GER30", "long", "ChatGPT", "long"),
        (5, "EUR/USD", "flat", "ChatGPT", "flat"),
    ]
    connection.executemany("INSERT INTO s VALUES (?, ?, ?, ?, ?)", rows)
    return connection


def _matching_ids(filters):
    """Zwraca id wierszy spełniających filtr zbudowany wspólnym budowniczym."""
    from transaction_report_filters import build_transaction_filter_conditions

    columns = {
        name: {"filter": "exact"}
        for name in ("product", "direction", "algorithm_name",
                     "signal_status")
    }
    conditions, values = build_transaction_filter_conditions(
        filters,
        column_definitions=columns,
        static_options={},
        expression_for=lambda name, _definition: f"s.{name}",
        legacy_signal_max_id=0,
    )
    where = " AND ".join(conditions) or "1"
    query = ("SELECT id FROM s AS s WHERE " + where + " ORDER BY id").replace(
        "%s", "?"
    )
    return [row[0] for row in _sqlite_signals().execute(query, values)]


def test_single_instrument_filter():
    assert _matching_ids({"product": ["EUR/USD"]}) == [1, 5]


def test_values_in_one_group_are_joined_by_or():
    assert _matching_ids({"product": ["EUR/USD", "USD/JPY"]}) == [1, 2, 3, 5]


def test_groups_are_joined_by_and():
    assert _matching_ids({
        "product": ["EUR/USD", "USD/JPY"],
        "direction": ["long", "short"],
        "algorithm_name": ["ChatGPT"],
    }) == [1, 2]


def test_adding_group_only_narrows_result():
    wide = _matching_ids({"product": ["EUR/USD", "USD/JPY"]})
    narrow = _matching_ids({
        "product": ["EUR/USD", "USD/JPY"], "signal_status": ["long"],
    })
    assert narrow == [1] and set(narrow) < set(wide)


def test_removed_group_widens_result():
    assert _matching_ids({"product": ["USD/JPY"], "algorithm_name": []}) == [2, 3]


def test_legacy_filter_with_hidden_criteria_still_matches():
    assert _matching_ids({
        "signal_status": ["short"], "algorithm_name": ["Grok"],
    }) == [3]


def test_saved_legacy_filter_roundtrips_through_tsv_encoding():
    from real_trading.filter_encoding import encode_filter_row

    line = encode_filter_row({
        "id": 1, "is_active": False, "max_signal_age_seconds": 300,
        "default_amount_pln": "10", "name": "Stary",
        "filters": {"signal_status": ["long"], "product": ["EUR/USD"]},
    })
    assert line.endswith("signal_status=long;product=EUR%2FUSD")
