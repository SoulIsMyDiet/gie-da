"""Testy mapowania instrumentów cTrader bez sieci."""

# Backend
from __future__ import annotations

from pathlib import Path

import pytest

from test_ctrader_accounts import REPLIES, CONFIG, make_service

from ctrader import routes
from ctrader.instruments.service import CTraderSymbolService
from ctrader.transport.connector import (
    CTraderAccountRequiredError,
    CTraderConnector,
)

SYMBOLS = {
    "symbol": [
        {"symbolId": 1, "symbolName": "EURUSD", "enabled": True},
        {"symbolId": 2, "symbolName": "US500", "enabled": True},
        {"symbolId": 3, "symbolName": "SPXUSD", "enabled": True},
        {"symbolId": 4, "symbolName": "DE40", "enabled": False},
    ]
}
DETAILS = {
    "symbol": [{"symbolId": 1, "digits": 5}, {"symbolId": 2, "digits": 2}]
}


def make_symbols(tmp_path: Path):
    """Tworzy usługę instrumentów z wybranym rachunkiem demo."""
    replies = {**REPLIES, 2114: (2115, SYMBOLS), 2116: (2117, DETAILS)}
    accounts, store, connection = make_service(tmp_path, replies)
    connector = CTraderConnector(
        CONFIG, accounts._sessions, accounts._connector._client_factory
    )
    return CTraderSymbolService(connector), accounts, connection


def test_mapping_keeps_unavailable_instruments(
    tmp_path: Path, monkeypatch
) -> None:
    """Brakujące i wyłączone symbole są widoczne, a lista jest pamiętana."""
    service, accounts, connection = make_symbols(tmp_path)
    accounts.select_account(10)
    monkeypatch.setattr(routes, "get_symbol_service", lambda: service)

    rows = {
        line.split("\t")[0]: line.split("\t")
        for line in routes.ctrader_instruments().splitlines()
    }
    routes.ctrader_instruments()

    assert rows["ES"][1:6] == ["US500", "US500", "2", "1", "2"]
    assert rows["GER30"][4] == "0"
    assert rows["AAPL"][4] == "0"
    assert connection.sent_types.count(2114) == 1


def test_account_must_be_selected(tmp_path: Path) -> None:
    """Bez rachunku nie łączymy się z serwerem."""
    service, _, connection = make_symbols(tmp_path)

    with pytest.raises(CTraderAccountRequiredError):
        service.list_instruments()

    assert connection.sent_types == []
