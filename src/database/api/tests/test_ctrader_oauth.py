"""Testy protokołu OAuth2 cTrader bez połączenia z siecią."""

# Backend
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.parse
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ctrader.auth.oauth import CTraderOAuthClient, CTraderOAuthError  # noqa: E402
from ctrader.config import CTraderConfig  # noqa: E402

CONFIG = CTraderConfig(
    client_id="app-id", client_secret="app-secret", token_key="key"
)


def test_authorization_url_is_read_only_and_has_no_secret() -> None:
    """Adres logowania prosi tylko o odczyt i nie ujawnia sekretu."""
    url = CTraderOAuthClient(CONFIG).authorization_url()

    query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
    assert query["scope"] == ["accounts"]
    assert query["redirect_uri"] == ["http://localhost:8080/callback"]
    assert "app-secret" not in url


def test_code_exchange_returns_tokens_with_expiry() -> None:
    """Czas wygaśnięcia liczymy od chwili wysłania żądania."""
    requested: list[str] = []

    def download(url: str) -> bytes:
        requested.append(url)
        return json.dumps(
            {"accessToken": "tajny-a", "refreshToken": "tajny-r", "expiresIn": 100,
             "errorCode": None}
        ).encode()

    tokens = CTraderOAuthClient(CONFIG, download, lambda: 1000.0).exchange_code("c")

    assert (tokens.access_token, tokens.refresh_token) == ("tajny-a", "tajny-r")
    assert tokens.expires_at == 1100.0
    assert "grant_type=authorization_code" in requested[0]
    assert "tajny" not in repr(tokens)


@pytest.mark.parametrize(
    "reply",
    [b'{"errorCode": "ACCESS_DENIED"}', b"not json", b'{"expiresIn": 1}'],
)
def test_invalid_reply_is_reported(reply: bytes) -> None:
    """Błędna odpowiedź nie tworzy pustych tokenów."""
    with pytest.raises(CTraderOAuthError):
        CTraderOAuthClient(CONFIG, lambda url: reply).refresh("r")


def test_transport_error_does_not_leak_secret() -> None:
    """Komunikat i kontekst wyjątku nie zawierają adresu z sekretem."""

    def download(url: str) -> bytes:
        raise urllib.error.URLError(url)

    with pytest.raises(CTraderOAuthError) as error:
        CTraderOAuthClient(CONFIG, download).exchange_code("c")

    assert "app-secret" not in str(error.value)
    assert error.value.__suppress_context__
