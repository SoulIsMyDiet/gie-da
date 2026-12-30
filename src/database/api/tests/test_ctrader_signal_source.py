"""Testy przełączenia obliczeń i strategii na świece cTrader (bez MySQL)."""

# Backend
from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ctrader.candles.collector import CandleCollector  # noqa: E402
from ctrader.candles.quotes import SpotQuoteBook  # noqa: E402
from ctrader.instruments.mapping import InstrumentMapping  # noqa: E402
from ctrader.instruments.service import CTraderInstrument  # noqa: E402
from ctrader.signal_view import create_signal_candle_view  # noqa: E402
from ctrader.strategy.sounds import SignalSoundCounter  # noqa: E402
from ctrader.strategy.trigger import (  # noqa: E402
    CTraderStrategyTrigger,
    strategy_symbol,
)
from signal_candle_source import (  # noqa: E402
    CandleSource,
    active_candle_source,
)

EURUSD = CTraderInstrument(
    InstrumentMapping("EUR/USD", "EUR/USD", "EURUSD"), 1, 5
)
NOW = 1_798_642_900.0
MINUTE = int(NOW // 60) - 1


def raw_bar(minute: int) -> dict:
    """Trendbar w formacie zwracanym przez serwer."""
    return {
        "utcTimestampInMinutes": minute, "low": 106142, "deltaOpen": 15,
        "deltaClose": 11, "deltaHigh": 16, "volume": 99,
    }


def test_override_selects_source(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ręczne wymuszenie ma pierwszeństwo przed konfiguracją cTrader."""
    monkeypatch.setenv("SIGNAL_CANDLE_SOURCE", "ctrader")

    assert active_candle_source() is CandleSource.CTRADER
    assert CandleSource.CTRADER.table == "candles_cTrader_M1"
    assert CandleSource.from_value(None) is CandleSource.IBKR


def test_unknown_environment_is_not_put_into_view_sql() -> None:
    """Nazwa środowiska trafia do SQL, więc tylko demo i live są dozwolone."""
    cursor = Mock()

    with pytest.raises(ValueError):
        create_signal_candle_view(cursor, "demo' OR 1=1 --")

    cursor.execute.assert_not_called()


def test_us500_is_known_to_strategies_as_es() -> None:
    """Strategie S&P 500 nie muszą znać nazwy z cTrader."""
    assert strategy_symbol("US500") == "ES"
    assert strategy_symbol("EUR/USD") == "EUR/USD"


def test_trigger_processes_oldest_first_and_survives_errors() -> None:
    """Błąd jednej świecy nie blokuje następnych, a dźwięki się sumują."""
    base = datetime(2026, 12, 1, tzinfo=timezone.utc)
    older = Mock(datetime=base, symbol="EUR/USD")
    newer = Mock(datetime=base + timedelta(minutes=1), symbol="EUR/USD")
    seen: list = []

    def process(candle: object) -> int:
        """Pierwsza świeca psuje strategię, druga daje sygnał."""
        seen.append(candle)
        if candle is older:
            raise RuntimeError("strategia")
        return 1

    sounds = SignalSoundCounter()
    trigger = CTraderStrategyTrigger(process, sounds)
    trigger.process([newer, older])
    trigger.stop()

    assert seen == [older, newer]
    assert sounds.take() == 1
    assert sounds.take() == 0


def _collect(last: datetime | None) -> list:
    """Zbiera dwie świece i zwraca to, co dostał odbiorca strategii."""
    repository = Mock()
    repository.last_candle_time.return_value = last
    downloader = Mock()
    downloader.download.return_value = [raw_bar(MINUTE - 1), raw_bar(MINUTE)]
    received: list = []
    collector = CandleCollector(
        repository, downloader, clock=lambda: NOW,
        on_new_candles=received.extend,
    )
    collector.collect(Mock(), 5, "demo", "IC", [EURUSD], SpotQuoteBook())
    return received


def test_only_new_candles_reach_strategies() -> None:
    """Świece już zapisane i pierwsze pobranie historii nie tworzą sygnałów."""
    previous = datetime.fromtimestamp((MINUTE - 1) * 60, timezone.utc)

    assert [c.datetime.timestamp() for c in _collect(previous)] == [MINUTE * 60]
    assert _collect(None) == []


def test_quiet_minute_uses_last_known_quote() -> None:
    """Gdy cena się nie zmienia, obowiązuje ostatnie BID/ASK (do 10 minut)."""
    quotes = SpotQuoteBook()
    quotes.handle_event({"payloadType": 2131, "payload": {
        "symbolId": 1, "bid": 106150, "ask": 106152,
        "timestamp": MINUTE * 60_000}})

    expected = (Decimal("1.0615"), Decimal("1.06152"))
    assert quotes.quote_for(1, MINUTE + 5) == expected
    assert quotes.quote_for(1, MINUTE + 10) == (None, None)
    assert quotes.quote_for(1, MINUTE - 1) == (None, None)
