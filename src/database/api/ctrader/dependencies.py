"""Tworzy obiekty integracji cTrader współdzielone przez endpointy."""

# Backend
from __future__ import annotations

from functools import lru_cache

from .accounts.service import CTraderAccountService
from .auth.oauth import CTraderOAuthClient
from .auth.session_service import CTraderSessionService
from .auth.token_store import EncryptedTokenStore
from .config import CTraderConfig


@lru_cache(maxsize=1)
def get_config() -> CTraderConfig:
    """Zwraca konfigurację odczytaną przy pierwszym użyciu.

    Raises:
        CTraderConfigurationError: Gdy środowisko ma złą wartość.
    """
    return CTraderConfig.from_environment()


@lru_cache(maxsize=1)
def get_session_service() -> CTraderSessionService:
    """Zwraca jedną usługę sesji dla całego procesu.

    Raises:
        CTraderConfigurationError: Gdy brakuje ustawień aplikacji.
        CTraderTokenStoreError: Gdy klucz szyfrujący jest nieprawidłowy.
    """
    config = get_config()
    config.require_configured()
    return CTraderSessionService(
        CTraderOAuthClient(config),
        EncryptedTokenStore(config.token_store_path, config.token_key or ""),
    )


def get_account_service() -> CTraderAccountService:
    """Zwraca obsługę rachunków opartą o wspólną sesję.

    Raises:
        CTraderConfigurationError: Gdy brakuje ustawie? aplikacji.
        CTraderTokenStoreError: Gdy klucz szyfrujący jest nieprawidłowy.
    """
    return CTraderAccountService(get_config(), get_session_service())
