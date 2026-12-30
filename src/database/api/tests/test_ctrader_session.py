"""Testy szyfrowanego magazynu, sesji i endpointów autoryzacji cTrader."""

# Backend
from __future__ import annotations

import logging
import sys
from pathlib import Path

import pytest
from cryptography.fernet import Fernet

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ctrader import routes  # noqa: E402
from ctrader.auth.log_redaction import CallbackQueryRedactionFilter  # noqa: E402
from ctrader.auth.oauth import CTraderOAuthError, CTraderTokens  # noqa: E402
from ctrader.auth.session_service import (  # noqa: E402
    CTraderAuthorizationRequiredError,
    CTraderSessionService,
)
from ctrader.auth.token_store import (  # noqa: E402
    CTraderSession,
    CTraderTokenStoreError,
    EncryptedTokenStore,
)


class FakeOAuth:
    """Udaje serwer autoryzacji."""

    def __init__(self) -> None:
        """Domyślnie odświeżanie się udaje."""
        self.fail_refresh = False

    def authorization_url(self) -> str:
        """Zwraca przykładowy adres."""
        return "https://example.test/login"

    def exchange_code(self, code: str) -> CTraderTokens:
        """Wydaje tokeny ważne długo."""
        return CTraderTokens("access-1", "refresh-1", 1_000_000.0)

    def refresh(self, refresh_token: str) -> CTraderTokens:
        """Wydaje nowe tokeny albo zgłasza błąd."""
        if self.fail_refresh:
            raise CTraderOAuthError("błąd")
        return CTraderTokens("access-2", "refresh-2", 5_000_000.0)


def make_store(tmp_path: Path) -> EncryptedTokenStore:
    """Tworzy magazyn w katalogu tymczasowym."""
    return EncryptedTokenStore(tmp_path / "session.enc", Fernet.generate_key().decode())


def test_tokens_are_encrypted_on_disk(tmp_path: Path) -> None:
    """Plik nie zawiera jawnych tokenów, a zły klucz go nie odczyta."""
    store = make_store(tmp_path)
    store.save(CTraderSession("jawny-access", "jawny-refresh", 1.0))

    content = (tmp_path / "session.enc").read_bytes()
    assert b"jawny" not in content
    assert store.load().refresh_token == "jawny-refresh"
    with pytest.raises(CTraderTokenStoreError):
        EncryptedTokenStore(
            tmp_path / "session.enc", Fernet.generate_key().decode()
        ).load()


def test_invalid_key_is_reported(tmp_path: Path) -> None:
    """Błędny klucz daje czytelny wyjątek."""
    with pytest.raises(CTraderTokenStoreError):
        EncryptedTokenStore(tmp_path / "s", "za-krótki")


def test_callback_without_started_login_is_rejected(tmp_path: Path) -> None:
    """Obca strona nie może podsunąć swojego kodu."""
    service = CTraderSessionService(FakeOAuth(), make_store(tmp_path))

    with pytest.raises(CTraderAuthorizationRequiredError):
        service.complete_authorization("code")


def test_session_is_refreshed_before_expiry(tmp_path: Path) -> None:
    """Token bliski wygaśnięcia zostaje zastąpiony i zapisany."""
    now = [0.0]
    oauth = FakeOAuth()
    store = make_store(tmp_path)
    service = CTraderSessionService(oauth, store, lambda: now[0])
    service.begin_authorization()
    service.complete_authorization("code")
    service.select_account(7, 123, "demo", "IC Markets")

    now[0] = 999_000.0
    oauth.fail_refresh = True
    assert service.active_session().access_token == "access-1"
    oauth.fail_refresh = False
    assert service.active_session().access_token == "access-2"
    assert store.load().account_id == 7


def test_callback_endpoint_and_status(tmp_path: Path, monkeypatch) -> None:
    """Pełny przebieg przez HTTP nie ujawnia tokenów."""
    service = CTraderSessionService(FakeOAuth(), make_store(tmp_path))
    monkeypatch.setattr(routes, "get_session_service", lambda: service)

    assert routes.ctrader_callback(code="x").status_code == 400
    assert routes.start_ctrader_authorization().startswith("https://")
    assert routes.ctrader_callback(code="x").status_code == 200
    status = routes.ctrader_status()
    assert "authorized\t1" in status
    assert "access-1" not in status


def test_access_log_hides_authorization_code() -> None:
    """Kod z adresu callback nie trafia do logów."""
    record = logging.LogRecord(
        "uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d',
        ("1.2.3.4", "GET", "/callback?code=tajny", "1.1", 200), None,
    )

    CallbackQueryRedactionFilter().filter(record)

    assert "tajny" not in record.getMessage()
