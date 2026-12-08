"""Sprawdza kalendarze sesji i aktywną listę produktów."""

from __future__ import annotations

import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from market_products import (  # noqa: E402
    MARKET_PROFILES,
    get_monitored_symbols,
    get_open_symbols,
    get_stale_candle_threshold_minutes,
    is_ibkr_product,
    is_market_open,
    is_monitored_product,
)


class MarketProductsTests(unittest.TestCase):
    """Weryfikuje sesje Forex, rynku akcji USA i rynku krypto."""

    def test_forex_session_opens_sunday_and_closes_friday_in_new_york_time(self) -> None:
        before_sunday_open = datetime(2026, 11, 15, 21, 59, tzinfo=timezone.utc)
        sunday_open = datetime(2026, 11, 15, 22, 0, tzinfo=timezone.utc)
        before_friday_close = datetime(2026, 11, 20, 21, 59, tzinfo=timezone.utc)
        friday_close = datetime(2026, 11, 20, 22, 0, tzinfo=timezone.utc)

        for symbol in ("EUR/USD", "USD/MXN", "USD/JPY"):
            with self.subTest(symbol=symbol):
                self.assertFalse(is_market_open(symbol, before_sunday_open))
                self.assertTrue(is_market_open(symbol, sunday_open))
                self.assertTrue(is_market_open(symbol, before_friday_close))
                self.assertFalse(is_market_open(symbol, friday_close))

    def test_us_equity_profile_respects_daily_exchange_session(self) -> None:
        profile = MARKET_PROFILES["us_equity"]

        self.assertFalse(
            profile.is_open(datetime(2026, 11, 18, 14, 29, tzinfo=timezone.utc))
        )
        self.assertTrue(
            profile.is_open(datetime(2026, 11, 18, 14, 30, tzinfo=timezone.utc))
        )
        self.assertFalse(
            profile.is_open(datetime(2026, 11, 18, 21, 0, tzinfo=timezone.utc))
        )
        self.assertFalse(
            profile.is_open(datetime(2026, 11, 21, 15, 0, tzinfo=timezone.utc))
        )
        self.assertTrue(
            is_market_open(
                "AAPL", datetime(2026, 11, 18, 14, 30, tzinfo=timezone.utc)
            )
        )

    def test_exchange_calendars_apply_holidays_and_short_sessions(self) -> None:
        """Kalendarz giełdy uwzględnia święta i skrócone sesje."""
        thanksgiving = datetime(2026, 11, 26, 15, 0, tzinfo=timezone.utc)
        thanksgiving_after_close = datetime(
            2026, 11, 26, 19, 0, tzinfo=timezone.utc
        )
        regular_session = datetime(2026, 11, 27, 15, 0, tzinfo=timezone.utc)

        self.assertFalse(is_market_open("AAPL", thanksgiving))
        self.assertTrue(is_market_open("ES", thanksgiving))
        self.assertFalse(is_market_open("ES", thanksgiving_after_close))
        self.assertTrue(is_market_open("AAPL", regular_session))
        self.assertTrue(is_market_open("ES", regular_session))

    def test_otc_products_keep_weekly_sessions_on_exchange_holidays(self) -> None:
        """Święto giełdy nie zamyka automatycznie rynków OTC."""
        thanksgiving = datetime(2026, 11, 26, 15, 0, tzinfo=timezone.utc)

        self.assertTrue(is_market_open("EUR/USD", thanksgiving))
        self.assertTrue(is_market_open("XAU/USD", thanksgiving))

    def test_stale_threshold_matches_stream_and_delayed_poll_types(self) -> None:
        """Strumienie i pollery opóźnione mają oddzielne progi świeżości."""
        self.assertEqual(get_stale_candle_threshold_minutes("EUR/USD"), 3)
        self.assertEqual(get_stale_candle_threshold_minutes("BTC/USD"), 5)
        self.assertEqual(get_stale_candle_threshold_minutes("GER30"), 5)
        self.assertEqual(get_stale_candle_threshold_minutes("ES"), 5)

    def test_crypto_profile_is_open_all_days(self) -> None:
        profile = MARKET_PROFILES["crypto_24_7"]
        timestamps = (
            datetime(2026, 11, 15, 3, 0, tzinfo=timezone.utc),
            datetime(2026, 11, 18, 12, 0, tzinfo=timezone.utc),
            datetime(2026, 11, 21, 23, 59, tzinfo=timezone.utc),
        )

        self.assertTrue(all(profile.is_open(timestamp) for timestamp in timestamps))

    def test_dax40_profile_excludes_the_winter_maintenance_window(self) -> None:
        profile = MARKET_PROFILES["dax_index"]
        timestamps = (
            (datetime(2026, 11, 18, 20, 59, tzinfo=timezone.utc), True),
            (datetime(2026, 11, 18, 21, 0, tzinfo=timezone.utc), False),
            (datetime(2026, 11, 18, 23, 0, tzinfo=timezone.utc), False),
            (datetime(2026, 11, 19, 0, 9, tzinfo=timezone.utc), False),
            (datetime(2026, 11, 19, 0, 10, tzinfo=timezone.utc), True),
            (datetime(2026, 11, 21, 12, 0, tzinfo=timezone.utc), False),
        )

        for timestamp, expected_open in timestamps:
            with self.subTest(timestamp=timestamp):
                self.assertEqual(profile.is_open(timestamp), expected_open)

    def test_dax40_profile_excludes_the_summer_maintenance_window(self) -> None:
        profile = MARKET_PROFILES["dax_index"]
        timestamps = (
            (datetime(2026, 6, 17, 19, 59, tzinfo=timezone.utc), True),
            (datetime(2026, 6, 17, 20, 0, tzinfo=timezone.utc), False),
            (datetime(2026, 6, 17, 23, 0, tzinfo=timezone.utc), False),
            (datetime(2026, 6, 18, 0, 9, tzinfo=timezone.utc), False),
            (datetime(2026, 6, 18, 0, 10, tzinfo=timezone.utc), True),
            (datetime(2026, 6, 20, 12, 0, tzinfo=timezone.utc), False),
        )

        for timestamp, expected_open in timestamps:
            with self.subTest(timestamp=timestamp):
                self.assertEqual(profile.is_open(timestamp), expected_open)

    def test_sp500_futures_profile_excludes_the_daily_maintenance_window(self) -> None:
        timestamps = (
            (datetime(2026, 11, 18, 21, 59, tzinfo=timezone.utc), True),
            (datetime(2026, 11, 18, 22, 0, tzinfo=timezone.utc), False),
            (datetime(2026, 11, 18, 22, 30, tzinfo=timezone.utc), False),
            (datetime(2026, 11, 18, 23, 0, tzinfo=timezone.utc), True),
            (datetime(2026, 11, 21, 12, 0, tzinfo=timezone.utc), False),
        )

        for timestamp, expected_open in timestamps:
            with self.subTest(timestamp=timestamp):
                self.assertEqual(is_market_open("ES", timestamp), expected_open)

    def test_only_available_products_are_monitored(self) -> None:
        expected_symbols = (
            "EUR/USD",
            "USD/MXN",
            "USD/JPY",
            "XAU/USD",
            "BTC/USD",
            "AAPL",
            "GER30",
            "ES",
        )
        self.assertEqual(get_monitored_symbols(), expected_symbols)
        self.assertEqual(
            get_open_symbols(datetime(2026, 11, 18, 12, 0, tzinfo=timezone.utc)),
            (
                "EUR/USD",
                "USD/MXN",
                "USD/JPY",
                "XAU/USD",
                "BTC/USD",
                "GER30",
                "ES",
            ),
        )
        self.assertEqual(
            get_open_symbols(datetime(2026, 11, 21, 12, 0, tzinfo=timezone.utc)),
            ("BTC/USD",),
        )
        self.assertTrue(is_monitored_product("GER30"))
        self.assertTrue(is_monitored_product("ES"))
        self.assertTrue(is_ibkr_product("GER30"))
        self.assertTrue(is_ibkr_product("ES"))
        self.assertFalse(is_ibkr_product("EUR/USD"))
        self.assertTrue(is_monitored_product("EUR/USD"))
        self.assertTrue(is_monitored_product("USD/MXN"))
        self.assertTrue(is_monitored_product("USD/JPY"))
        self.assertTrue(is_monitored_product("XAU/USD"))
        self.assertTrue(is_monitored_product("BTC/USD"))
        self.assertTrue(is_monitored_product("AAPL"))

    def test_unknown_symbols_are_not_treated_as_configured_products(self) -> None:
        with self.assertRaisesRegex(ValueError, "nie jest skonfigurowany"):
            is_market_open(
                "NOT_A_PRODUCT",
                datetime(2026, 11, 18, 15, 0, tzinfo=timezone.utc),
            )


if __name__ == "__main__":
    unittest.main()
