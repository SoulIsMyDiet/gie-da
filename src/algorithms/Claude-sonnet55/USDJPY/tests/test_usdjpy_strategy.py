"""Testy wskaźników, harmonogramu i diagnostyki strategii USD/JPY."""

from datetime import date, datetime, time, timedelta, timezone
import json
import math
import sys
from pathlib import Path
from unittest.mock import Mock

import pandas as pd
import pytest

DIRECTORY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(DIRECTORY))

import config  # noqa: E402
import backtest  # noqa: E402
import calibrate  # noqa: E402
import indicators  # noqa: E402
import schedule  # noqa: E402
import signal_logic  # noqa: E402

UTC = timezone.utc


def _candles(count: int, start: datetime) -> list[dict]:
    """Tworzy deterministyczne świece OHLCV do testów bez dostępu do bazy."""
    candles = []
    for index in range(count):
        price = 155.0 + 0.003 * index + 0.004 * math.sin(index / 3)
        candles.append(
            {
                "timestamp_utc": start + timedelta(minutes=index),
                "open": price - 0.002,
                "high": price + 0.006,
                "low": price - 0.006,
                "close": price,
                "volume": 100.0,
            }
        )
    return candles


def test_configuration_matches_confirmed_usdjpy_settings():
    """Sprawdza symbole, pip, zaokrąglenie i potwierdzone parametry."""
    assert config.DB_SYMBOL == "USD/JPY"
    assert config.INSTRUMENT_NAME == "USDJPY"
    assert config.INSTRUMENT_PARAMS_NAME == "USD/JPY"
    assert config.PRICE_DECIMALS == 3
    assert config.SIGNAL_PRICE_DECIMALS == 5
    assert config.PIP_SIZE == 0.01
    assert config.ASSUMED_COST_PIPS == 0.8
    assert config.SAVE_NONE_SIGNALS is False
    assert config.BEEP_ENABLED is True


@pytest.mark.parametrize(
    "relative_volume,minimum,expected",
    [(None, 0.5, True), (0.4, 0.5, False), (0.5, 0.5, True)],
)
def test_missing_relative_volume_is_neutral_but_low_measured_volume_blocks(
    relative_volume, minimum, expected
):
    """Pomija brak pomiaru, lecz odrzuca wolumen dostępny poniżej progu."""
    assert signal_logic._relative_volume_meets_minimum(
        relative_volume, minimum
    ) is expected


def test_indicators_use_wilder_smoothing_and_first_true_range():
    """Sprawdza przykładowe TR, ATR i RSI Wildera."""
    frame = pd.DataFrame(
        [
            {"open": 10, "high": 12, "low": 9, "close": 11},
            {"open": 11, "high": 14, "low": 10, "close": 13},
            {"open": 13, "high": 14, "low": 11, "close": 12},
        ]
    )
    assert indicators.true_range(frame).tolist() == pytest.approx([3, 4, 3])
    assert indicators.wilder_atr(frame, 2).iloc[-1] == pytest.approx(3.25)
    rsi = indicators.wilder_rsi(pd.Series([1, 2, 1, 2, 3]), 3)
    assert rsi.iloc[-1] == pytest.approx(100 - 100 / (1 + (7 / 9) / (2 / 9)))


def test_anchored_vwap_uses_typical_price_mean_without_volume():
    """Zastępuje VWAP średnią cen typowych, gdy świece nie mają wolumenu."""
    opened = datetime(2026, 1, 5, 22, 0, tzinfo=UTC)
    candles = _candles(3, opened)
    for candle in candles:
        candle["volume"] = None
    expected = sum(
        (candle["high"] + candle["low"] + candle["close"]) / 3
        for candle in candles
    ) / len(candles)

    value, session_start, method = indicators.anchored_vwap(
        pd.DataFrame(candles), opened + timedelta(minutes=2)
    )

    assert value == pytest.approx(expected)
    assert session_start == opened
    assert method == "typical_price_mean"


def test_anchored_vwap_keeps_volume_weighting_when_volume_exists():
    """Zachowuje klasyczny VWAP, kiedy dostępne są dodatnie wolumeny."""
    opened = datetime(2026, 1, 5, 22, 0, tzinfo=UTC)
    candles = _candles(3, opened)
    for candle, volume in zip(candles, (1.0, 3.0, 2.0)):
        candle["volume"] = volume
    typical_prices = [
        (candle["high"] + candle["low"] + candle["close"]) / 3
        for candle in candles
    ]
    expected = sum(
        price * candle["volume"]
        for price, candle in zip(typical_prices, candles)
    ) / 6.0

    value, _, method = indicators.anchored_vwap(
        pd.DataFrame(candles), opened + timedelta(minutes=2)
    )

    assert value == pytest.approx(expected)
    assert method == "volume_weighted"


def test_m5_uses_four_real_closed_minutes_and_drops_open_bucket():
    """Agreguje cztery z pięciu świec rzeczywistych, bez bieżącego kubełka."""
    opened = datetime(2026, 1, 5, 0, 0, tzinfo=UTC)
    candles = _candles(5, opened)
    aggregated = indicators.aggregate_m5(
        pd.DataFrame(candles[:4]), opened + timedelta(minutes=5)
    )
    assert len(aggregated) == 1
    assert aggregated.iloc[0]["close"] == candles[3]["close"]
    assert indicators.aggregate_m5(
        pd.DataFrame(candles[:3]), opened + timedelta(minutes=5)
    ).empty
    assert indicators.aggregate_m5(
        pd.DataFrame(candles[:4]), opened + timedelta(minutes=4, seconds=59)
    ).empty


def test_dst_offsets_are_taken_from_tokyo_london_and_new_york_zones():
    """Weryfikuje niezależne przejścia DST USA, UE i UK oraz brak DST w Tokio."""
    us_only_week = date(2026, 3, 9)
    eu_uk_summer_week = date(2026, 3, 30)
    tokyo_time = schedule.tokyo_open(us_only_week)
    london_us_only = schedule.london_open(us_only_week)
    london_summer = schedule.london_open(eu_uk_summer_week)
    ny_open = schedule.ny_open(us_only_week)
    assert tokyo_time.astimezone(UTC).hour == 0
    assert london_us_only.astimezone(UTC).hour == 8
    assert london_summer.astimezone(UTC).hour == 7
    assert ny_open.astimezone(UTC).hour == 12

    autumn_uk_open = schedule.london_open(date(2026, 10, 26))
    autumn_ny_open = schedule.ny_open(date(2026, 10, 26))
    us_winter_open = schedule.ny_open(date(2026, 11, 2))
    assert autumn_uk_open.astimezone(UTC).hour == 8
    assert autumn_ny_open.astimezone(UTC).hour == 12
    assert us_winter_open.astimezone(UTC).hour == 13


def test_trading_schedule_matches_forex_week_and_has_no_daily_rollover_gap():
    """Pomija weekend, ale nie tworzy fikcyjnej dziennej przerwy rollover."""
    friday_before_close = datetime(2026, 1, 9, 21, 59, tzinfo=UTC)
    friday_after_close = datetime(2026, 1, 9, 22, 0, tzinfo=UTC)
    sunday_before_open = datetime(2026, 1, 11, 21, 59, tzinfo=UTC)
    sunday_after_open = datetime(2026, 1, 11, 22, 0, tzinfo=UTC)
    assert schedule.is_trading_minute(friday_before_close)
    assert not schedule.is_trading_minute(friday_after_close)
    assert not schedule.is_trading_minute(sunday_before_open)
    assert schedule.is_trading_minute(sunday_after_open)

    rollover_start = datetime(2026, 1, 5, 16, 55, tzinfo=schedule.NEW_YORK)
    rollover_end = datetime(2026, 1, 5, 17, 5, tzinfo=schedule.NEW_YORK)
    expected = schedule.expected_candle_opens(rollover_start, rollover_end)
    assert len(expected) == 10
    assert schedule.segment_id(rollover_start) == schedule.segment_id(rollover_end)


def test_signal_window_uses_japan_and_us_timezones_with_dst():
    """Potwierdza początek po 09:15 JST oraz blackout do następnego otwarcia."""
    tokyo_start = datetime(2026, 3, 30, 9, 15, tzinfo=schedule.TOKYO)
    before_tokyo = tokyo_start - timedelta(minutes=1)
    ny_rollover = datetime(2026, 3, 30, 16, 56, tzinfo=schedule.NEW_YORK)
    assert schedule.signal_window_open(tokyo_start)
    assert not schedule.signal_window_open(before_tokyo)
    assert "rollover" in schedule.blackout_codes(ny_rollover)


def test_session_helpers_report_region_specific_open_times():
    """Sprawdza otwarcia sesji i klasyfikację przecięcia Londyn–Nowy Jork."""
    day = date(2026, 3, 30)
    assert schedule.tokyo_open(day).hour == 9
    assert schedule.london_open(day).hour == 8
    assert schedule.ny_open(day).hour == 8
    overlap = datetime(2026, 3, 30, 13, 30, tzinfo=UTC)
    assert schedule.session_name(overlap) == "OVERLAP"


def test_single_missing_minute_is_counted_but_not_blocked():
    """Jedna luka pozostaje w diagnostyce, ale nie przekracza dozwolonego progu."""
    start = datetime(2026, 1, 5, 20, 20, tzinfo=UTC)
    candles = _candles(60, start)
    del candles[8]
    missing, longest = signal_logic._missing_state(candles, candles[-1]["timestamp_utc"])
    assert missing == 1
    assert longest == 1
    assert not (
        longest > config.MAX_CONSECUTIVE_MISSING
        or missing > config.MAX_MISSING_IN_60
    )


def test_two_consecutive_missing_minutes_exceed_the_gap_limit():
    """Blokuje dwa kolejne braki wśród oczekiwanych minut handlowych."""
    start = datetime(2026, 1, 5, 20, 20, tzinfo=UTC)
    candles = _candles(60, start)
    del candles[8:10]

    missing, longest = signal_logic._missing_state(
        candles, candles[-1]["timestamp_utc"]
    )

    assert missing == 2
    assert longest == 2
    assert longest > config.MAX_CONSECUTIVE_MISSING


def test_short_segment_reports_warmup_even_when_other_filters_apply():
    """Dodaje warmup do NONE na początku nowego segmentu."""
    opened = datetime(2026, 1, 11, 22, 0, tzinfo=UTC)
    result = signal_logic.generate_signal(
        _candles(1, opened), now=opened + timedelta(minutes=1)
    )

    assert result["signal"] == "NONE"
    assert "warmup" in result["blocked_by"]


def test_atr_anomaly_starts_a_fifteen_minute_spike_cooldown():
    """Rozpoznaje pojedynczy zakres 5× i kończy cooldown dokładnie po 15 minutach."""
    opened = datetime(2026, 1, 5, 13, 0, tzinfo=UTC)
    candles = _candles(75, opened)
    for candle in candles:
        candle["open"] = candle["close"]
        candle["high"] = candle["close"] + 0.005
        candle["low"] = candle["close"] - 0.005
    candles[59]["high"] = candles[59]["close"] + 0.025
    candles[59]["low"] = candles[59]["close"] - 0.025
    rows = indicators.build_m1_indicators(pd.DataFrame(candles))
    spike_series = signal_logic._range_spike_series(rows)
    spike_time = candles[59]["timestamp_utc"]

    cooldown_at_spike = signal_logic._recent_spike_times(
        rows.iloc[:60], spike_series.iloc[:60], spike_time
    )
    cooldown_after_14 = signal_logic._recent_spike_times(
        rows.iloc[:74],
        spike_series.iloc[:74],
        spike_time + timedelta(minutes=14),
    )
    cooldown_after_15 = signal_logic._recent_spike_times(
        rows, spike_series, spike_time + timedelta(minutes=15)
    )

    assert spike_series.iloc[59] < config.RANGE_SPIKE_MAX_RATIO
    assert cooldown_at_spike == [spike_time]
    assert cooldown_after_14 == [spike_time]
    assert cooldown_after_15 == []


def test_forming_candle_is_removed_and_closed_timestamp_is_exact():
    """Nie używa formowanej świecy, a wynik zapisuje czas zamknięcia w epoch."""
    opened = datetime(2026, 1, 5, 22, 0, tzinfo=UTC)
    candles = _candles(2, opened)
    result = signal_logic.generate_signal(
        candles,
        now=opened + timedelta(minutes=2),
    )
    assert result["timestamp"] == int((opened + timedelta(minutes=2)).timestamp())
    assert result["candle_open_time"].endswith("+01:00")
    assert result["instrument"] == "USDJPY"
    assert result["params"]["atr14_pips"] is None
    assert result["signal"] == "NONE"


def test_stale_data_and_outside_session_return_none_with_polish_reason():
    """Oznacza stary zestaw danych i blokadę poza oknem jako NONE."""
    opened = datetime(2026, 1, 5, 22, 0, tzinfo=UTC)
    candles = _candles(80, opened)
    result = signal_logic.generate_signal(
        candles,
        now=opened + timedelta(minutes=84),
    )
    assert result["signal"] == "NONE"
    assert "stale_data" in result["blocked_by"]
    assert isinstance(result["reason"], str)
    assert result["reason"].endswith(".")


def test_output_contains_requested_diagnostics_and_serializes_without_nan():
    """Sprawdza pola wyniku, parametry oraz brak niepoprawnych NaN w JSON."""
    opened = datetime(2026, 1, 5, 0, 0, tzinfo=UTC)
    candles = _candles(100, opened)
    now = candles[-1]["timestamp_utc"] + timedelta(minutes=1)
    result = signal_logic.generate_signal(candles, now=now)
    encoded = json.dumps(result, ensure_ascii=False, allow_nan=False)
    decoded = json.loads(encoded)
    assert decoded["instrument"] == "USDJPY"
    assert decoded["timestamp"] == int(now.timestamp())
    assert decoded["candle_open_time"].endswith("+01:00")
    for key in (
        "atr14_pips",
        "atr_ratio",
        "ema20_5m",
        "efficiency_ratio_30",
        "range_spike_ratio",
        "missing_candles_60m",
        "data_age_minutes",
        "segment_candles",
        "minutes_since_tokyo_open",
    ):
        assert key in decoded["params"]
    assert decoded["max_hold_minutes"] == 20


def test_qualified_setup_returns_long_levels_and_polish_reason(monkeypatch):
    """Przekłada poprawny setup na cenę wejścia, TP/SL i opis po polsku."""
    opened = datetime(2026, 1, 5, 13, 26, tzinfo=UTC)
    candles = _candles(100, opened)
    for candle in candles:
        candle["high"] = max(candle["open"], candle["close"]) + 0.01
        candle["low"] = min(candle["open"], candle["close"]) - 0.01
        candle["volume"] = None
    monkeypatch.setattr(
        signal_logic,
        "_detect_setups",
        Mock(
            return_value=[
                {
                    "setup": "TREND_PULLBACK",
                    "direction": "LONG",
                    "score": 80,
                    "reasons": ["odbicie i potwierdzenie"],
                }
            ]
        ),
    )

    result = signal_logic.generate_signal(
        candles, now=opened + timedelta(minutes=100)
    )

    assert result["signal"] == "LONG"
    assert result["setup"] == "TREND_PULLBACK"
    assert result["score"] == 80
    assert result["price"] == pytest.approx(
        round(candles[-1]["close"], config.SIGNAL_PRICE_DECIMALS)
    )
    assert result["tp_price"] > result["price"]
    assert result["sl_price"] < result["price"]
    assert result["reason"].startswith("Spełnione warunki setupu")
    assert result["params"]["rel_volume"] is None
    assert result["params"]["vwap_method"] == "typical_price_mean"


def test_manual_holiday_and_news_blackouts_are_used(monkeypatch):
    """Stosuje ręczne daty bez handlu i przedziały ważnych publikacji."""
    event_time = datetime(2026, 1, 5, 13, 30, tzinfo=UTC)
    day = event_time.astimezone(schedule.WARSAW).date()
    monkeypatch.setattr(schedule, "NO_TRADE_DATES", {day})
    assert schedule.is_holiday(event_time)
    monkeypatch.setattr(
        schedule,
        "NEWS_BLACKOUTS",
        [
            {
                "start": "2026-01-05T13:29:00+00:00",
                "end": "2026-01-05T13:31:00+00:00",
                "timezone": "UTC",
                "code": "news",
            }
        ],
    )
    assert "news" in schedule.blackout_codes(event_time)


def test_scheduled_publication_and_fixing_blackouts_follow_local_zones(monkeypatch):
    """Rozpoznaje wydarzenia w ET/JST i uwzględnia daty z konfiguracji."""
    us_data = datetime(2026, 3, 23, 8, 32, tzinfo=schedule.NEW_YORK)
    tokyo_fixing = datetime(2026, 3, 23, 9, 55, tzinfo=schedule.TOKYO)
    fomc = datetime(2026, 3, 23, 14, 10, tzinfo=schedule.NEW_YORK)
    boj = datetime(2026, 3, 23, 10, 0, tzinfo=schedule.TOKYO)
    monkeypatch.setattr(schedule, "FOMC_DATES", {fomc.date()})
    monkeypatch.setattr(schedule, "HIGH_IMPACT_DAYS", {boj.date()})

    assert "us_0830" in schedule.blackout_codes(us_data)
    assert "tokyo_fixing" in schedule.blackout_codes(tokyo_fixing)
    assert "fomc" in schedule.blackout_codes(fomc)
    assert "high_impact_day" in schedule.blackout_codes(boj)


def test_zero_volume_and_constant_prices_return_none_without_exception():
    """Obsługuje zerowy wolumen i stałe ceny bez błędu dzielenia."""
    opened = datetime(2026, 1, 5, 13, 26, tzinfo=UTC)
    candles = _candles(100, opened)
    for candle in candles:
        candle.update(
            open=155.0,
            high=155.0,
            low=155.0,
            close=155.0,
            volume=0.0,
        )

    result = signal_logic.generate_signal(
        candles, now=opened + timedelta(minutes=100)
    )

    assert result["signal"] == "NONE"
    assert "low_relative_volume" not in result["blocked_by"]
    assert "atr_out_of_range" in result["blocked_by"]


def test_result_reason_for_no_setup_is_exact_polish_sentence():
    """Używa wymaganego domyślnego zdania dla braku setupu."""
    assert signal_logic._reason(["no_setup"], "NONE", None) == (
        "Warunki LONG ani SHORT nie zostały spełnione."
    )


def test_backtest_stops_before_take_profit_when_both_levels_hit():
    """Wybiera SL jako pierwszy, gdy TP i SL wypadają w tym samym OHLC."""
    opened = datetime(2026, 1, 5, 22, 0, tzinfo=UTC)
    candles = _candles(3, opened)
    candles[1]["high"] = 155.2
    candles[1]["low"] = 154.8
    signal = {
        "signal": "LONG",
        "setup": "RANGE_BREAKOUT",
        "price": 155.0,
        "tp_price": 155.1,
        "sl_price": 154.9,
        "candle_open_time": opened.isoformat(),
    }
    trade = backtest._trade_result(candles, 0, signal)
    assert trade["exit_reason"] == "stop_loss"
    assert trade["exit_price"] == 154.9
    assert trade["pnl_pips"] < 0


def test_backtest_closes_at_the_forex_segment_boundary():
    """Zamyka pozycję na piątkowym zamknięciu zamiast przenosić ją przez weekend."""
    opened = datetime(2026, 1, 9, 21, 40, tzinfo=UTC)
    candles = _candles(21, opened)
    signal = {
        "signal": "LONG",
        "setup": "TREND_PULLBACK",
        "price": 155.0,
        "tp_price": 200.0,
        "sl_price": 100.0,
        "candle_open_time": opened.isoformat(),
    }

    trade = backtest._trade_result(candles, 0, signal)

    assert trade["exit_reason"] == "segment_end"
    assert datetime.fromisoformat(trade["exit_time"]) == datetime(
        2026, 1, 9, 22, 0, tzinfo=UTC
    )


def test_backtest_time_stop_is_at_most_twenty_minutes():
    """Nie utrzymuje pozycji dłużej niż skonfigurowany maksymalny czas."""
    opened = datetime(2026, 1, 5, 20, 0, tzinfo=UTC)
    candles = _candles(30, opened)
    signal = {
        "signal": "LONG",
        "setup": "TREND_PULLBACK",
        "price": 155.0,
        "tp_price": 200.0,
        "sl_price": 100.0,
        "candle_open_time": opened.isoformat(),
    }

    trade = backtest._trade_result(candles, 0, signal)

    assert trade["exit_reason"] == "time_stop"
    assert datetime.fromisoformat(trade["exit_time"]) == datetime(
        2026, 1, 5, 20, 21, tzinfo=UTC
    )


def test_calibration_excludes_open_candles_and_does_not_change_config():
    """Pomija niedomkniętą świecę i zwraca wymagane przedziały percentyli."""
    opened = datetime(2026, 1, 5, 22, 0, tzinfo=UTC)
    candles = _candles(100, opened)
    report = calibrate.calibration_report(
        candles, now=opened + timedelta(minutes=99, seconds=30)
    )
    assert "TOKYO_RANGE_PIPS" in report
    assert "TOKYO" in report and "OVERLAP" in report
    assert isinstance(report["suggestions"], list)
    assert config.RANGE_MIN_PIPS == 15.0


def test_calibration_reports_tokyo_range_under_tokyo_session():
    """Pokazuje rozkład zakresu sesji Tokio także w statystykach TOKYO."""
    opened = datetime(2026, 1, 5, 0, 0, tzinfo=UTC)
    candles = _candles(200, opened)
    report = calibrate.calibration_report(
        candles, now=opened + timedelta(minutes=200)
    )

    assert report["TOKYO"]["tokyo_range_pips"]
    assert report["TOKYO_RANGE_PIPS"] == report["TOKYO"]["tokyo_range_pips"]
