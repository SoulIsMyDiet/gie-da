"""Testy alternatywnych wariantów TP/SL: poziomy, symulacja, serwis, raporty."""

import os
import sys
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock

import pytest

os.environ.setdefault("MYSQL_HOST", "localhost")
os.environ.setdefault("MYSQL_USER", "test")
os.environ.setdefault("MYSQL_PASSWORD", "test")
os.environ.setdefault("MYSQL_DATABASE", "test")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from transaction_report_aggregator import FilteredSelection  # noqa: E402
from transaction_report_filters import TRANSACTION_REPORT_FROM_CLAUSE  # noqa: E402
from transaction_variant_definitions import (  # noqa: E402
    ALL_VARIANT_KEYS,
    ALTERNATIVE_VARIANTS,
    ORIGINAL_VARIANT,
    get_variant_definition,
    validate_variant_key,
)
from transaction_variant_levels import calculate_variant_levels  # noqa: E402
from transaction_variant_report_sql import build_report_from_clause  # noqa: E402
from transaction_variant_service import TransactionVariantService  # noqa: E402
from transaction_variant_simulator import (  # noqa: E402
    MarketCandle,
    SourceTransaction,
    simulate_variant,
)

T0 = datetime(2026, 1, 5, 10, 0)


def _variant(key: str):
    """Zwraca definicję wariantu o podanym kluczu."""
    return get_variant_definition(key)


def _source(direction="long", product="EUR/USD", open_price="100", tp="110",
            sl="95", status="closed", signal_price=None) -> SourceTransaction:
    """Buduje transakcję źródłową otwartą natychmiast o czasie T0."""
    return SourceTransaction(
        transaction_id=1, product=product, direction=direction,
        open_price=Decimal(open_price), take_profit_price=Decimal(tp),
        stop_loss_price=Decimal(sl), true_spread=Decimal("0"),
        signal_price=Decimal(signal_price or open_price), status=status,
        signal_close_utc=T0, opened_at_utc=T0,
    )


def _candles(*ranges: tuple[str, str]) -> list[MarketCandle]:
    """Tworzy kolejne świece M1 od T0 z parami (high, low)."""
    return [
        MarketCandle(T0 + timedelta(minutes=i), Decimal(high), Decimal(low))
        for i, (high, low) in enumerate(ranges)
    ]


# --- Backend: obliczanie poziomów -------------------------------------------

@pytest.mark.parametrize("key,tp,sl", [
    ("safe", "109", "95.5"),
    ("moderate_tp", "111.5", "95"),
    ("moderate_sl", "110", "94.25"),
    ("risky", "111", "94.5"),
])
def test_long_levels_change_only_distances(key, tp, sl):
    """Przykład ze specyfikacji: TP 10 → 9/11, odległości liczone od wejścia."""
    levels = calculate_variant_levels(
        "long", "GER30", "100", "110", "95", _variant(key)
    )
    assert levels.reason is None
    assert levels.take_profit_price == Decimal(tp)
    assert levels.stop_loss_price == Decimal(sl)


@pytest.mark.parametrize("key,tp,sl", [
    ("safe", "91", "104.5"),
    ("risky", "89", "105.5"),
])
def test_short_levels_stay_on_correct_sides(key, tp, sl):
    """Dla SHORT TP leży poniżej wejścia, a SL powyżej."""
    levels = calculate_variant_levels(
        "short", "GER30", "100", "90", "105", _variant(key)
    )
    assert (levels.take_profit_price, levels.stop_loss_price) == (
        Decimal(tp), Decimal(sl)
    )


def test_levels_respect_instrument_precision():
    """USD/JPY zaokrąglamy do 3 miejsc, a GER30 do 2."""
    jpy = calculate_variant_levels(
        "long", "USD/JPY", "150.000", "150.333", "149.777", _variant("safe")
    )
    assert jpy.take_profit_price == Decimal("150.300")
    ger = calculate_variant_levels(
        "long", "GER30", "100", "100.33", "99", _variant("risky")
    )
    assert ger.take_profit_price == Decimal("100.36")


@pytest.mark.parametrize("args,reason", [
    (("flat", "GER30", "100", "110", "95"), "invalid_direction"),
    (("long", "GER30", "100", None, "95"), "missing_prices"),
    (("long", "GER30", None, "110", "95"), "missing_prices"),
    (("long", "GER30", "100", "90", "95"), "invalid_levels"),
    (("long", "GER30", "100", "100", "95"), "zero_distance"),
])
def test_levels_report_reason_instead_of_guessing(args, reason):
    """Brak lub niespójność cen daje przyczynę, a nie sztuczne ceny."""
    levels = calculate_variant_levels(*args, _variant("safe"))
    assert levels.reason == reason
    assert levels.take_profit_price is None


def test_definitions_have_four_alternatives_and_original():
    """Mamy oryginał i dokładnie cztery warianty alternatywne."""
    assert ALL_VARIANT_KEYS == (
        "original", "safe", "moderate_tp", "moderate_sl", "risky"
    )
    assert len(ALTERNATIVE_VARIANTS) == 4
    with pytest.raises(ValueError):
        validate_variant_key("x'; DROP TABLE t; --")


# --- Backend: symulacja ------------------------------------------------------

def test_take_profit_hit_closes_variant():
    """Osiągnięcie TP zamyka wariant dodatnim wynikiem."""
    result = simulate_variant(
        _source(), _variant("safe"), _candles(("101", "99"), ("109.5", "100"))
    )
    assert result.simulation_status == "closed"
    assert result.exit_reason == "take_profit"
    assert result.transaction_saldo == Decimal("9")
    assert result.closed_at_utc == T0 + timedelta(minutes=2)


def test_stop_loss_hit_closes_variant_with_loss():
    """Osiągnięcie SL zamyka wariant stratą."""
    result = simulate_variant(
        _source(direction="short", tp="90", sl="105"), _variant("risky"),
        _candles(("100", "99"), ("105.6", "100")),
    )
    assert result.exit_reason == "stop_loss"
    assert result.transaction_saldo < 0


def test_variants_can_differ_for_same_market_data():
    """Ten sam rynek: oryginał nie trafia w TP=110, wariant bezpieczny (109) tak."""
    candles = _candles(("109.2", "99"))
    safe = simulate_variant(_source(), _variant("safe"), candles)
    risky = simulate_variant(_source(), _variant("risky"), candles)
    assert safe.exit_reason == "take_profit"
    assert risky.simulation_status == "in progress"
    assert risky.transaction_saldo is None


def test_no_level_reached_is_not_closed_and_has_no_result():
    """Brak rozstrzygnięcia nie dostaje sztucznego wyniku."""
    result = simulate_variant(
        _source(status="in progress"), _variant("safe"), _candles(("101", "99"))
    )
    assert result.simulation_status == "in progress"
    assert result.transaction_100zl_deal is None


def test_same_candle_conflict_uses_existing_stop_loss_priority():
    """Gdy świeca obejmuje TP i SL, obowiązuje dotychczasowa reguła (SL)."""
    result = simulate_variant(
        _source(), _variant("risky"), _candles(("120", "90"))
    )
    assert result.same_candle_conflict is True
    assert result.exit_reason == "stop_loss"


def test_no_candles_for_closed_source_is_retriable_no_data():
    """Brak świec: no_data z przyczyną, którą da się ponowić."""
    result = simulate_variant(_source(), _variant("safe"), [])
    assert result.simulation_status == "no_data"
    assert result.status_reason == "no_candles"
    assert result.is_final is False


def test_missing_candle_before_exit_does_not_block_result():
    """Wpisy z candle_gaps są ignorowane, tak jak w oryginalnej symulacji."""
    candles = [MarketCandle(T0 + timedelta(minutes=2), Decimal("120"), Decimal("100"))]
    result = simulate_variant(_source(), _variant("safe"), candles)
    assert result.simulation_status == "closed"
    assert result.status_reason is None


def test_missing_prices_give_final_no_data():
    """Brak ceny TP daje ostateczny status no_data."""
    source = _source()
    source = SourceTransaction(**{**source.__dict__, "take_profit_price": None})
    result = simulate_variant(source, _variant("safe"), _candles(("101", "99")))
    assert result.simulation_status == "no_data"
    assert result.status_reason == "missing_prices"
    assert result.is_final is True


@pytest.mark.parametrize("status,expected", [
    ("canceled", "canceled"), ("awaiting", "awaiting"),
])
def test_lifecycle_before_open_is_copied(status, expected):
    """Wariant nie zmienia wejścia, więc anulowanie i oczekiwanie są wspólne."""
    result = simulate_variant(_source(status=status), _variant("safe"), [])
    assert result.simulation_status == expected


# --- Backend: serwis (błędy nie blokują zapisu) ------------------------------

def test_new_transaction_sync_never_raises_and_rolls_back_to_savepoint():
    """Błąd wariantów jest połykany, a zapis oryginału pozostaje nietknięty."""
    cursor = Mock()
    executed: list[str] = []

    def execute(sql, params=None):
        executed.append(sql)
        if "FROM transactions" in sql or "SELECT" in sql.upper():
            raise RuntimeError("awaria bazy")

    cursor.execute.side_effect = execute
    stats = TransactionVariantService().sync_new_transactions_safely(cursor, [7])
    assert stats.failed == 1
    assert any(sql.startswith("ROLLBACK TO SAVEPOINT") for sql in executed)
    assert not any(sql.strip().upper().startswith(("UPDATE TRANSACTIONS",
                                                   "DELETE")) for sql in executed)


def test_savepoint_failure_is_swallowed():
    """Nawet brak SAVEPOINT nie przerywa zapisu transakcji."""
    cursor = Mock()
    cursor.execute.side_effect = RuntimeError("brak połączenia")
    assert TransactionVariantService().sync_new_transactions_safely(
        cursor, [1]
    ).failed == 1


# --- Backend: SQL raportu ----------------------------------------------------

def test_original_variant_keeps_legacy_from_clause():
    """Wariant oryginalny używa niezmienionej klauzuli FROM."""
    assert build_report_from_clause(ORIGINAL_VARIANT) == TRANSACTION_REPORT_FROM_CLAUSE


@pytest.mark.parametrize("key", ["safe", "moderate_tp", "moderate_sl", "risky"])
def test_alternative_from_clause_substitutes_derived_table(key):
    """Alias t wskazuje tabelę pochodną z wynikami wybranego wariantu."""
    clause = build_report_from_clause(key)
    assert f"v.variant_type = '{key}'" in clause
    assert "AS t ON t.signal_id = s.id" in clause
    assert "JOIN `transactions` AS t" not in clause
    assert "no_data" in clause


def test_unknown_variant_is_rejected_before_sql():
    """Nieznany klucz nie może trafić do SQL."""
    with pytest.raises(ValueError):
        build_report_from_clause("safe' OR '1'='1")


def test_selection_defaults_to_original_clause():
    """FilteredSelection bez klauzuli korzysta z oryginalnego FROM."""
    assert FilteredSelection("WHERE 1=1", ()).from_clause == TRANSACTION_REPORT_FROM_CLAUSE
