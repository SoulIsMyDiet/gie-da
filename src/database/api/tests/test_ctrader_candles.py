"""Testy pobierania świec cTrader bez sieci i bez MySQL."""

# Backend
from __future__ import annotations

import sys
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ctrader.candles.collector import CandleCollector  # noqa: E402
from ctrader.candles.decoder import decode_trendbar  # noqa: E402
from ctrader.candles.history import TrendbarDownloader  # noqa: E402
from ctrader.candles.quotes import SpotQuoteBook  # noqa: E402
from ctrader.instruments.mapping import InstrumentMapping  # noqa: E402
from ctrader.instruments.service import CTraderInstrument  # noqa: E402
from ctrader.transport.client import CTraderApiError  # noqa: E402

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


def test_trendbar_is_decoded_as_bid_candle() -> None:
    """Ceny powstają z ``low`` i przesunięć; forming bar jest pomijany."""
    candle = decode_trendbar(raw_bar(MINUTE), EURUSD, 5, "demo", "IC", NOW)

    assert (candle.open, candle.high, candle.low, candle.close) == (
        Decimal("1.06157"), Decimal("1.06158"),
        Decimal("1.06142"), Decimal("1.06153"),
    )
    assert candle.price_basis == "BID"
    assert candle.acquisition_mode == "LIVE"
    assert candle.datetime == datetime.fromtimestamp(MINUTE * 60, timezone.utc)
    assert decode_trendbar(raw_bar(MINUTE + 1), EURUSD, 5, "demo", "", NOW) is None


def test_downloader_fetches_older_part_when_response_is_cut() -> None:
    """``hasMore`` powoduje dociągnięcie wcześniejszych świec."""
    client = Mock()
    client.request.side_effect = [
        {"trendbar": [raw_bar(100)], "hasMore": True},
        {"trendbar": [raw_bar(50)], "hasMore": False},
    ]

    bars = TrendbarDownloader(sleep=lambda _: None).download(
        client, 1, 1, 0, 101 * 60_000
    )

    assert [bar["utcTimestampInMinutes"] for bar in bars] == [50, 100]
    assert client.request.call_args_list[1].args[1]["toTimestamp"] == 5999999


def test_live_candle_gets_quote_from_its_minute() -> None:
    """Spread z notowań trafia do świecy zebranej na żywo."""
    quotes = SpotQuoteBook()
    quotes.handle_event(
        {"payloadType": 2131, "payload": {
            "symbolId": 1, "bid": 106150, "timestamp": MINUTE * 60_000}}
    )
    quotes.handle_event(
        {"payloadType": 2131, "payload": {
            "symbolId": 1, "ask": 106152, "timestamp": MINUTE * 60_000 + 9}}
    )
    repository = Mock()
    repository.last_candle_time.return_value = None
    downloader = Mock()
    downloader.download.return_value = [raw_bar(MINUTE)]
    collector = CandleCollector(repository, downloader, clock=lambda: NOW)

    failed = collector.collect(
        Mock(), 5, "demo", "IC", [EURUSD], quotes
    )

    (saved,) = repository.save_candles.call_args.args[0]
    assert failed == []
    assert (saved.bid, saved.ask) == (Decimal("1.0615"), Decimal("1.06152"))


def test_one_failing_instrument_does_not_stop_others() -> None:
    """Odmowa dla instrumentu trafia na listę, pozostałe działają."""
    repository = Mock()
    repository.last_candle_time.return_value = None
    downloader = Mock()
    downloader.download.side_effect = [CTraderApiError("NOT_ALLOWED"), []]
    collector = CandleCollector(repository, downloader, clock=lambda: NOW)

    failed = collector.collect(
        Mock(), 5, "demo", "IC", [EURUSD, EURUSD], SpotQuoteBook()
    )

    assert failed == ["EUR/USD"]
    repository.save_candles.assert_called_once_with([])
