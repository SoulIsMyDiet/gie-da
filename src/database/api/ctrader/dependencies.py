"""Tworzy obiekty integracji cTrader współdzielone przez endpointy."""

# Backend
from __future__ import annotations

from functools import lru_cache

from .accounts.service import CTraderAccountService
from .auth.oauth import CTraderOAuthClient
from .auth.session_service import CTraderSessionService
from .auth.token_store import EncryptedTokenStore
from .candles.collector import CandleCollector
from .candles.worker import CTraderCandleWorker
from .config import CTraderConfig
from .instruments.service import CTraderSymbolService
from .repository import CTraderMarketDataRepository
from .transport.connector import CTraderConnector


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
        CTraderConfigurationError: Gdy brakuje ustawień aplikacji.
        CTraderTokenStoreError: Gdy klucz szyfrujący jest nieprawidłowy.
    """
    return CTraderAccountService(get_config(), get_session_service())


def get_candle_worker(
    database_settings: dict, on_new_candles=None, on_history_saved=None
) -> CTraderCandleWorker:
    """Tworzy wątek zbierający świece (uruchamia go ``app.py``).

    Args:
        database_settings: Ustawienia MySQL aplikacji.
        on_new_candles: Odbiorca nowych świec na żywo albo ``None``.
        on_history_saved: Odbiorca instrumentów z dosłanymi świecami.

    Raises:
        CTraderConfigurationError: Gdy brakuje ustawień aplikacji.
        CTraderTokenStoreError: Gdy klucz szyfrujący jest nieprawidłowy.
    """
    config = get_config()
    return CTraderCandleWorker(
        config,
        CTraderConnector(config, get_session_service()),
        get_symbol_service(),
        CandleCollector(
            CTraderMarketDataRepository(database_settings),
            on_new_candles=on_new_candles,
            on_history_saved=on_history_saved,
        ),
    )


@lru_cache(maxsize=1)
def get_symbol_service() -> CTraderSymbolService:
    """Zwraca obsługę instrumentów; pamięta listę, aby oszczędzać żądania.

    Raises:
        CTraderConfigurationError: Gdy brakuje ustawień aplikacji.
        CTraderTokenStoreError: Gdy klucz szyfrujący jest nieprawidłowy.
    """
    return CTraderSymbolService(
        CTraderConnector(get_config(), get_session_service())
    )
