"""Bezpieczne ustawienia środowiska dla przyszłego klienta cTrader Open API."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Mapping


class CTraderConfigurationError(ValueError):
    """Informuje o niepoprawnej lub niekompletnej konfiguracji cTrader."""


# Backend
DEFAULT_REDIRECT_URI = "http://localhost:8080/callback"
DEFAULT_TOKEN_STORE_PATH = "/var/lib/ctrader/session.enc"


@dataclass(frozen=True)
class CTraderConfig:
    """Przechowuje ustawienia aplikacji cTrader, bez danych sesji użytkownika.

    Tokeny i numer rachunku program pozyskuje sam (OAuth2) i trzyma w
    zaszyfrowanym magazynie. Sekrety s? ukrywane w reprezentacji obiektu,
    aby przypadkowo nie trafiły do logów.
    """

    client_id: str | None = None
    client_secret: str | None = field(default=None, repr=False)
    redirect_uri: str = DEFAULT_REDIRECT_URI
    environment: str = "demo"
    token_key: str | None = field(default=None, repr=False)
    token_store_path: str = DEFAULT_TOKEN_STORE_PATH

    @classmethod
    def from_environment(
        cls, environ: Mapping[str, str] | None = None
    ) -> CTraderConfig:
        """Odczytuje konfiguracj? z procesu bez wymagania jej przy starcie API.

        Args:
            environ: Źródło zmiennych; domyślnie bieżące środowisko procesu.

        Returns:
            Konfigurację, która może być niekompletna, gdy cTrader jest wyłączony.

        Raises:
            CTraderConfigurationError: Gdy środowisko ma nieprawidłową wartość.
        """
        values = os.environ if environ is None else environ

        def read(name: str) -> str | None:
            """Odczytuje wartość bez spacji i zamienia pustą na brak."""
            value = values.get(name, "").strip()
            return value or None

        environment = (read("CTRADER_ENVIRONMENT") or "demo").lower()
        if environment not in {"demo", "live"}:
            raise CTraderConfigurationError(
                "CTRADER_ENVIRONMENT musi mieć wartość 'demo' albo 'live'."
            )

        return cls(
            client_id=read("CTRADER_CLIENT_ID"),
            client_secret=read("CTRADER_CLIENT_SECRET"),
            redirect_uri=read("CTRADER_REDIRECT_URI") or DEFAULT_REDIRECT_URI,
            environment=environment,
            token_key=read("CTRADER_TOKEN_KEY"),
            token_store_path=(
                read("CTRADER_TOKEN_STORE_PATH") or DEFAULT_TOKEN_STORE_PATH
            ),
        )

    @property
    def missing_settings(self) -> tuple[str, ...]:
        """Zwraca nazwy brakujących zmiennych potrzebnych do autoryzacji.

        Returns:
            Nazwy nieustawionych zmiennych środowiskowych, bez ich wartości.
        """
        required = (
            ("CTRADER_CLIENT_ID", self.client_id),
            ("CTRADER_CLIENT_SECRET", self.client_secret),
            ("CTRADER_TOKEN_KEY", self.token_key),
        )
        return tuple(name for name, value in required if value is None)

    @property
    def is_configured(self) -> bool:
        """Informuje, czy ustawienia pozwalają rozpocząć autoryzację."""
        return not self.missing_settings

    def require_configured(self) -> None:
        """Zgłasza błąd z nazwami brakujących ustawień przed próbą połączenia.

        Raises:
            CTraderConfigurationError: Gdy konfiguracja nie jest kompletna.
        """
        missing = self.missing_settings
        if missing:
            raise CTraderConfigurationError(
                "Brak konfiguracji cTrader: " + ", ".join(missing)
            )
