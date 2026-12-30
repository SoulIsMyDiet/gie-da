"""Zaszyfrowany magazyn sesji cTrader w pliku na trwałym wolumenie."""

# Backend
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken


class CTraderTokenStoreError(RuntimeError):
    """Informuje, że magazynu nie można odczytać lub zaszyfrować."""


@dataclass(frozen=True)
class CTraderSession:
    """Dane sesji użytkownika: tokeny i wybrany rachunek.

    Tokeny są ukryte w reprezentacji obiektu, aby nie trafiły do logów.
    """

    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)
    expires_at: float
    account_id: int | None = None
    account_login: int | None = None
    account_environment: str | None = None
    broker_name: str | None = None


class EncryptedTokenStore:
    """Zapisuje i odczytuje sesję szyfrowaną algorytmem Fernet."""

    def __init__(self, path: str | Path, key: str) -> None:
        """Przygotowuje szyfr z kluczem trzymanym poza magazynem.

        Args:
            path: Plik z zaszyfrowaną sesją.
            key: Klucz Fernet ze zmiennej CTRADER_TOKEN_KEY.

        Raises:
            CTraderTokenStoreError: Gdy klucz ma nieprawidłowy format.
        """
        try:
            self._cipher = Fernet(key.encode("ascii"))
        except (ValueError, UnicodeEncodeError):
            raise CTraderTokenStoreError(
                "CTRADER_TOKEN_KEY ma nieprawidłowy format."
            ) from None
        self._path = Path(path)

    def load(self) -> CTraderSession | None:
        """Odczytuje zapisaną sesję.

        Returns:
            Sesję albo ``None``, gdy użytkownik jeszcze się nie autoryzował.

        Raises:
            CTraderTokenStoreError: Gdy klucz nie pasuje, plik jest uszkodzony
                lub nie można go odczytać.
        """
        try:
            encrypted = self._path.read_bytes()
        except FileNotFoundError:
            return None
        except OSError:
            raise CTraderTokenStoreError(
                "Nie można odczytać magazynu tokenów."
            ) from None
        try:
            return CTraderSession(**json.loads(self._cipher.decrypt(encrypted)))
        except (InvalidToken, ValueError, TypeError):
            raise CTraderTokenStoreError(
                "Magazyn tokenów jest uszkodzony lub klucz się zmienił. "
                "Autoryzuj cTrader ponownie."
            ) from None

    def save(self, session: CTraderSession) -> None:
        """Szyfruje sesję i podmienia plik w jednej operacji.

        Args:
            session: Dane do zapisania.

        Raises:
            CTraderTokenStoreError: Gdy nie można zapisać pliku.
        """
        encrypted = self._cipher.encrypt(
            json.dumps(asdict(session)).encode("utf-8")
        )
        temporary = self._path.with_name(self._path.name + ".tmp")
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            descriptor = os.open(
                temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600
            )
            with os.fdopen(descriptor, "wb") as file:
                file.write(encrypted)
            # Podmiana chroni przed urwanym plikiem po awarii w trakcie zapisu.
            os.replace(temporary, self._path)
        except OSError:
            raise CTraderTokenStoreError(
                "Nie można zapisać magazynu tokenów."
            ) from None
