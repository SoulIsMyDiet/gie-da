"""Testy zestawienia transakcji LIVE z symulowanymi (bez bazy i bez zleceń)."""

import sys
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from real_trading.comparison import (  # noqa: E402
    ROW_COLUMNS,
    SUMMARY_COLUMNS,
    apply_computed_filters,
    build_comparison_row,
    build_summary,
    encode_row,
    encode_summary,
)


def record(**overrides):
    """Bazowe zlecenie LONG EURUSD z symulacją zamkniętą."""
    base = {
        "transaction_id": 5, "signal_id": 9, "product": "EURUSD",
        "direction": "long", "algorithm_name": "Alg", "currency": "USD",
        "quantity": "1000", "planned_entry_price": "1.1000",
        "contract_multiplier": "1", "fx_rate_to_pln": "4",
        "sim_open_price": "1.0999", "sim_status": "closed",
        "sim_saldo": "0.0020", "status": "filled",
    }
    base.update(overrides)
    return base


def fill(role, quantity, price, commission="1", currency="PLN"):
    return {"role": role, "quantity": quantity, "price": price,
            "commission": commission, "commission_currency": currency}


def test_closed_long_with_unfavorable_slippage():
    row = build_comparison_row(record(), [
        fill("entry", "1000", "1.1002"), fill("take_profit", "1000", "1.1022"),
    ])
    assert row["status"] == "zamknięta"
    assert row["slippage_kind"] == "niekorzystny"
    assert row["real_result"] == Decimal("0.0020") * 1000 * 4  # 8 PLN
    assert row["commission"] == Decimal("2")
    assert row["real_net_result"] == Decimal("6")
    assert row["sim_result"] == Decimal("8")  # ta sama ilość co LIVE
    assert row["difference"] == Decimal("-2")
    assert row["real_notional"] != row["real_result"]


def test_short_favorable_and_multiple_fill_prices():
    row = build_comparison_row(
        record(direction="short", planned_entry_price="100",
               product="GER30", currency="EUR", sim_saldo="1"),
        [fill("entry", "1", "100.2"), fill("entry", "3", "100.4"),
         fill("stop_loss", "4", "101", currency="EUR")],
    )
    assert row["filled_entry"] == Decimal("100.35")
    assert row["slippage_kind"] == "korzystny"
    assert row["slippage_pips"] is None  # brak przelicznika dla indeksu
    # dwie prowizje w PLN (2) + jedna w EUR przeliczona kursem 4 (4)
    assert row["commission"] == Decimal("6")


def test_entry_limit_margin_is_recorded_separately_from_slippage():
    row = build_comparison_row(
        record(entry_limit_price="1.1550"), [fill("entry", "1000", "1.1002")]
    )
    assert row["entry_limit"] == Decimal("1.1550")
    assert row["limit_margin_abs"] == Decimal("0.0550")
    assert row["limit_margin_pct"] == Decimal("5")
    assert row["slippage_abs"] == Decimal("0.0002")
    missing = build_comparison_row(record(), [fill("entry", "1000", "1.1")])
    assert missing["limit_margin_abs"] is None


def test_open_trade_is_not_final():
    row = build_comparison_row(record(), [fill("entry", "1000", "1.1")])
    assert row["status"] == "otwarta"
    assert row["real_result"] is None and row["difference"] is None


def test_partial_fill_flag_and_closed_quantity():
    row = build_comparison_row(record(), [
        fill("entry", "400", "1.1"), fill("take_profit", "400", "1.102"),
    ])
    assert row["partial"] is True
    assert row["real_result"] == Decimal("0.002") * 400 * 4


def test_missing_data_stays_none():
    row = build_comparison_row(
        record(planned_entry_price=None, contract_multiplier=None,
               sim_status=None, sim_saldo=None, sim_open_price=None),
        [fill("entry", "1000", "1.1", commission=None),
         fill("take_profit", "1000", "1.102", commission=None)],
    )
    assert row["slippage_kind"] is None and row["slippage_abs"] is None
    assert row["real_result"] is None and row["commission"] is None
    assert row["matched"] is False and row["sim_result"] is None
    assert encode_row(row).split("\t")[ROW_COLUMNS.index("sim_result")] == ""


def test_no_executions_is_not_filled():
    row = build_comparison_row(record(status="rejected"), [])
    assert row["status"] == "niewykonana"
    assert row["filled_entry"] is None and row["filled_quantity"] is None


def test_summary_counts_only_available_metrics():
    closed = build_comparison_row(record(), [
        fill("entry", "1000", "1.1002"), fill("take_profit", "1000", "1.1022"),
    ])
    open_row = build_comparison_row(record(sim_status=None), [
        fill("entry", "1000", "1.0998")])
    summary = build_summary([closed, open_row])
    assert summary["live_count"] == 2 and summary["unmatched_count"] == 1
    assert summary["open_count"] == 1 and summary["closed_count"] == 1
    assert summary["real_sum"] == Decimal("6")
    assert summary["real_average"] == Decimal("6")  # otwarta nie liczy się
    assert summary["favorable_count"] == 1
    assert summary["unfavorable_count"] == 1
    assert len(encode_summary(summary, 2).split("\t")) == len(SUMMARY_COLUMNS)


def test_computed_filters_apply_to_all_rows():
    closed = build_comparison_row(record(), [
        fill("entry", "1000", "1.1002"), fill("take_profit", "1000", "1.1022"),
    ])
    open_row = build_comparison_row(record(), [fill("entry", "1000", "1.1")])
    only_closed = apply_computed_filters(
        [closed, open_row], {"status": "zamknięta"})
    assert only_closed == [closed]
    assert apply_computed_filters([closed, open_row], {"result": "zysk"}) \
        == [closed]
    assert apply_computed_filters(
        [closed, open_row], {"slippage_kind": "zerowy"}) == [open_row]
