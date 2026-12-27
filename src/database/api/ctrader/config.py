"""Bezpieczne ustawienia środowiska dla przyszłego klienta cTrader Open API."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Mapping


class CTraderConfigurationError(ValueError):
    """Informuje o niepoprawnej lub niekompletnej konfiguracji cTrader."""


@dataclass(frozen=True)
class CTraderConfig:
    """Przechowuje opcjonalne ustawienia cTrader bez wymuszania ich przy starcie.

    Sekrety są pobierane wyłącznie ze zmiennych środowiskowych i ukrywane
    w reprezentacji obiektu, aby przypadkowo nie trafiły do logów.
    """

    client_id: str | None = None
    client_secret: str | None = field(default=None, repr=False)
    redirect_uri: str | None = None
    access_token: str | None = field(default=None, repr=False)
    refresh_token: str | None = field(default=None, repr=False)
    account_id: int | None = None
    environment: str | None = None

    @classmethod
    def from_environment(
        cls, environ: Mapping[str, str] | None = None
    ) -> CTraderConfig:
        """Odczytuje konfigurację z procesu bez wymagania jej przy starcie API.

        Args:
            environ: Źródło zmiennych; domyślnie bieżące środowisko procesu.

        Returns:
            Konfigurację, która może być niekompletna, gdy cTrader jest wyłączony.

        Raises:
            CTraderConfigurationError: Gdy identyfikator konta lub środowisko
                mają nieprawidłową wartość.
        """
        values = os.environ if environ is None else environ

        def read(name: str) -> str | None:
            """Odczytuje wartość bez spacji i zamienia pustą na brak."""
            value = values.get(name, "").strip()
            return value or None

        account_id_text = read("CTRADER_ACCOUNT_ID")
        try:
            account_id = int(account_id_text) if account_id_text else None
        except ValueError as error:
            raise CTraderConfigurationError(
                "CTRADER_ACCOUNT_ID musi być dodatnią liczbą całkowitą."
            ) from error
        if account_id is not None and not (
            0 < account_id <= 9_223_372_036_854_775_807
        ):
            raise CTraderConfigurationError(
                "CTRADER_ACCOUNT_ID musi mieścić się w dodatnim zakresie int64."
            )

        environment = read("CTRADER_ENVIRONMENT")
        if environment is not None:
            environment = environment.lower()
            if environment not in {"demo", "live"}:
                raise CTraderConfigurationError(
                    "CTRADER_ENVIRONMENT musi mieć wartość 'demo' albo 'live'."
                )

        return cls(
            client_id=read("CTRADER_CLIENT_ID"),
            client_secret=read("CTRADER_CLIENT_SECRET"),
            redirect_uri=read("CTRADER_REDIRECT_URI"),
            access_token=read("CTRADER_ACCESS_TOKEN"),
            refresh_token=read("CTRADER_REFRESH_TOKEN"),
            account_id=account_id,
            environment=environment,
        )

    @property
    def missing_settings(self) -> tuple[str, ...]:
        """Zwraca wymagane zmienne brakujące do autoryzacji konta.

        Returns:
            Nazwy nieustawionych zmiennych środowiskowych, bez ich wartości.
        """
        required = (
            ("CTRADER_CLIENT_ID", self.client_id),
            ("CTRADER_CLIENT_SECRET", self.client_secret),
            ("CTRADER_ACCESS_TOKEN", self.access_token),
            ("CTRADER_REFRESH_TOKEN", self.refresh_token),
            ("CTRADER_ACCOUNT_ID", self.account_id),
            ("CTRADER_ENVIRONMENT", self.environment),
        )
        return tuple(name for name, value in required if value is None)

    @property
    def is_configured(self) -> bool:
        """Informuje, czy są dostępne ustawienia wymagane do sesji cTrader."""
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
