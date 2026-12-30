"""Testy źródła „cTrader” w zestawieniu świec."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app  # noqa: E402
from ctrader.comparison import build_comparison_source  # noqa: E402


def test_zrodlo_ctrader_jest_w_katalogu_porownan() -> None:
    """Widok „Zestawienie świec” dostaje z API pozycję cTrader."""
    response = app.candle_comparison_sources()

    assert "ctrader\tcTrader (ES ↔ US500 CFD)\t1\t0" in response.body.decode()


def test_laczenie_tlumaczy_es_na_us500_i_pilnuje_srodowiska() -> None:
    """ES łączy się z US500, a świece live nie mieszają się z demo."""
    with patch.dict("os.environ", {"CTRADER_ENVIRONMENT": "live"}):
        source = build_comparison_source()

    clause = app._candle_comparison_join_clause(source)

    assert "INNER JOIN `candles_cTrader` AS comparison" in clause
    assert "CASE ibkr.symbol WHEN 'ES' THEN 'US500' ELSE ibkr.symbol END" in clause
    assert "comparison.environment = 'live'" in clause
    assert "comparison.timeframe = 'M1'" in clause
    assert "comparison.datetime = ibkr.datetime" in clause


def test_bledne_srodowisko_nie_zatrzymuje_api() -> None:
    """Literówka w konfiguracji daje bezpieczne ``demo``."""
    with patch.dict("os.environ", {"CTRADER_ENVIRONMENT": "xyz"}):
        source = build_comparison_source()

    assert "comparison.environment = 'demo'" in str(source["row_filter"])
