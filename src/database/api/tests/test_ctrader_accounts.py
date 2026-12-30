"""Testy klienta API i obsługi rachunków cTrader bez sieci."""

# Backend
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ctrader import routes  # noqa: E402
from ctrader.accounts.service import CTraderAccountService  # noqa: E402
from ctrader.auth.session_service import CTraderSessionService  # noqa: E402
from ctrader.auth.token_store import (  # noqa: E402
    CTraderSession,
    EncryptedTokenStore,
)
from ctrader.config import CTraderConfig  # noqa: E402
from ctrader.transport.client import CTraderApiClient, CTraderApiError  # noqa: E402

CONFIG = CTraderConfig(client_id="id", client_secret="s", token_key="k")


class FakeConnection:
    """Odpowiada na żądania tak jak serwer cTrader."""

    def __init__(self, replies: dict[int, tuple[int, dict]]) -> None:
        """Przyjmuje odpowiedzi przypisane do typu żądania."""
        self._replies = replies
        self._queue: list[str] = []
        self.sent_types: list[int] = []

    def send(self, message: str) -> None:
        """Kolejkuje najpierw heartbeat, a potem właściwą odpowiedź."""
        data = json.loads(message)
        self.sent_types.append(data["payloadType"])
        reply_type, payload = self._replies[data["payloadType"]]
        self._queue.append(json.dumps({"payloadType": 51, "payload": {}}))
        self._queue.append(
            json.dumps(
                {
                    "clientMsgId": data["clientMsgId"],
                    "payloadType": reply_type,
                    "payload": payload,
                }
            )
        )

    def recv(self, timeout: float) -> str:
        """Oddaje kolejny komunikat."""
        return self._queue.pop(0)

    def close(self) -> None:
        """Nic do zamknięcia."""


ACCOUNTS = {
    "ctidTraderAccount": [
        {"ctidTraderAccountId": 10, "isLive": False, "traderLogin": 111,
         "brokerTitleShort": "IC Markets"},
        {"ctidTraderAccountId": 20, "isLive": True, "traderLogin": 222},
    ]
}
REPLIES = {2100: (2101, {}), 2149: (2150, ACCOUNTS), 2102: (2103, {})}


def make_service(tmp_path: Path, replies=REPLIES):
    """Tworzy usługę z zapisaną sesją i sztucznym połączeniem."""
    store = EncryptedTokenStore(
        tmp_path / "s.enc", Fernet.generate_key().decode()
    )
    store.save(CTraderSession("a", "r", 10**12))
    sessions = CTraderSessionService(None, store)
    connection = FakeConnection(replies)
    service = CTraderAccountService(
        CONFIG,
        sessions,
        lambda environment: CTraderApiClient(environment, lambda host: connection),
    )
    return service, store, connection


def test_single_demo_account_is_selected_automatically(tmp_path: Path) -> None:
    """Rachunek live nie pojawia się w środowisku demo."""
    service, store, connection = make_service(tmp_path)

    accounts = service.list_accounts()

    assert [item.account_id for item in accounts] == [10]
    assert store.load().account_id == 10
    assert connection.sent_types == [2100, 2149, 2102]


def test_foreign_account_cannot_be_selected(tmp_path: Path) -> None:
    """Nie można wybrać rachunku z innego środowiska."""
    service, store, _ = make_service(tmp_path)

    with pytest.raises(CTraderApiError):
        service.select_account(20)

    assert store.load().account_id is None


def test_api_error_is_raised_with_code(tmp_path: Path) -> None:
    """Odmowa serwera trafia do wywołującego."""
    replies = {2100: (2142, {"errorCode": "CH_CLIENT_AUTH_FAILURE"})}
    service, _, _ = make_service(tmp_path, replies)

    with pytest.raises(CTraderApiError) as error:
        service.list_accounts()

    assert error.value.error_code == "CH_CLIENT_AUTH_FAILURE"


def test_endpoints_return_tab_separated_rows(tmp_path: Path, monkeypatch) -> None:
    """Program C++ dostaje proste wiersze, a brak sesji daje kod 409."""
    service, store, _ = make_service(tmp_path)
    monkeypatch.setattr(routes, "get_account_service", lambda: service)
    monkeypatch.setattr(routes, "get_session_service", lambda: service._sessions)

    assert routes.ctrader_accounts() == "10\t111\tIC Markets\t1\n"
    assert routes.select_ctrader_account(10).startswith("10\t111")

    (tmp_path / "s.enc").unlink()
    with pytest.raises(HTTPException) as error:
        routes.ctrader_accounts()
    assert error.value.status_code == 409