"""Testy wyznaczania minuty INSERT oraz weryfikacji świecy początkowej."""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from transaction_start_time import (  # noqa: E402
    find_insert_minute_utc,
    market_candle_exists,
    uses_insert_time_anchor,
)


def test_insert_minute_is_rounded_down_without_rewriting_market_time() -> None:
    """Zaokrągla insert_date do minuty i szuka źródła po rynkowym UTC."""
    cursor = Mock()
    cursor.fetchone.return_value = (1_796_933_578,)
    source_timestamp = 1_796_932_620

    insert_minute = find_insert_minute_utc(
        cursor, "GER30", source_timestamp
    )

    assert insert_minute == datetime(2026, 12, 10, 20, 12)
    query, values = cursor.execute.call_args.args
    assert "UNIX_TIMESTAMP(insert_date)" in query
    assert "DATE_SUB" in query
    assert values == (
        "GER30",
        datetime.fromtimestamp(source_timestamp, timezone.utc).replace(
            tzinfo=None
        ),
    )


def test_insert_time_anchor_applies_only_to_new_ger30_and_es_signals() -> None:
    """Ogranicza nowy punkt startu do wskazanych symboli i nowych ID."""
    assert not uses_insert_time_anchor(7744, "GER30")
    assert uses_insert_time_anchor(7745, "GER30")
    assert uses_insert_time_anchor(7745, "ES")
    assert not uses_insert_time_anchor(7745, "EUR/USD")


def test_market_candle_must_match_the_requested_minute_exactly() -> None:
    """Sprawdza dokładny rynkowy timestamp świecy, bez dopasowania przybliżonego."""
    cursor = Mock()
    cursor.fetchone.return_value = (1,)
    start_minute = datetime(2026, 12, 10, 20, 12, tzinfo=timezone.utc)

    assert market_candle_exists(cursor, "GER30", start_minute)

    query, values = cursor.execute.call_args.args
    assert "DATE_SUB" in query
    assert "LIMIT 1" in query
    assert values == ("GER30", datetime(2026, 12, 10, 20, 12))
