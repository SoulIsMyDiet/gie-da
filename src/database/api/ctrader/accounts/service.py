"""Pobiera rachunki użytkownika i uwierzytelnia wybrany rachunek."""

# Backend
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ..auth.session_service import CTraderSessionService
from ..config import CTraderConfig
from ..transport import payload_types
from ..transport.client import CTraderApiClient, CTraderApiError


@dataclass(frozen=True)
class CTraderAccount:
    """Rachunek udostępniony aplikacji."""

    account_id: int
    login: int
    broker_name: str
    environment: str


class CTraderAccountService:
    """Zarządza rachunkami w wybranym środowisku (demo lub live)."""

    def __init__(
        self,
        config: CTraderConfig,
        sessions: CTraderSessionService,
        client_factory: Callable[[str], CTraderApiClient] = CTraderApiClient,
    ) -> None:
        """Zapamiętuje zależności.

        Args:
            config: Ustawienia aplikacji.
            sessions: Dostęp do ważnych tokenów.
            client_factory: Tworzy połączenie dla środowiska.
        """
        self._config = config
        self._sessions = sessions
        self._client_factory = client_factory

    def list_accounts(self) -> list[CTraderAccount]:
        """Zwraca rachunki bieżącego środowiska i sam wybiera jedyny.

        Returns:
            Rachunki pasujące do ``CTRADER_ENVIRONMENT``.

        Raises:
            CTraderAuthorizationRequiredError: Gdy brak autoryzacji.
            CTraderOAuthError: Gdy nie udało się odświeżyć tokenu.
            CTraderTokenStoreError: Gdy magazynu nie można użyć.
            CTraderApiError: Gdy API odmówi lub jest nieosiągalne.
        """
        session = self._sessions.active_session()
        with self._connect_application() as client:
            accounts = self._fetch_accounts(client, session.access_token)
            current_is_valid = any(
                item.account_id == session.account_id for item in accounts
            )
            if not current_is_valid and len(accounts) == 1:
                self._authenticate(client, accounts[0], session.access_token)
        return accounts

    def select_account(self, account_id: int) -> CTraderAccount:
        """Uwierzytelnia rachunek i zapisuje go jako używany.

        Args:
            account_id: Identyfikator z ``list_accounts``.

        Returns:
            Wybrany rachunek.

        Raises:
            CTraderApiError: Gdy rachunek nie należy do tego środowiska albo
                API odmówi dostępu.
            CTraderAuthorizationRequiredError: Gdy brak autoryzacji.
        """
        session = self._sessions.active_session()
        with self._connect_application() as client:
            accounts = self._fetch_accounts(client, session.access_token)
            account = next(
                (item for item in accounts if item.account_id == account_id),
                None,
            )
            if account is None:
                raise CTraderApiError(
                    "ACCOUNT_NOT_AVAILABLE",
                    f"(brak rachunku w środowisku {self._config.environment})",
                )
            self._authenticate(client, account, session.access_token)
        return account

    def _connect_application(self) -> CTraderApiClient:
        """Łączy się i uwierzytelnia aplikację.

        Returns:
            Otwarty, uwierzytelniony klient.

        Raises:
            CTraderApiError: Gdy połączenie lub uwierzytelnienie się nie uda.
        """
        client = self._client_factory(self._config.environment)
        try:
            client.request(
                payload_types.APPLICATION_AUTH_REQ,
                {
                    "clientId": self._config.client_id,
                    "clientSecret": self._config.client_secret,
                },
            )
        except CTraderApiError:
            client.close()
            raise
        return client

    def _fetch_accounts(
        self, client: CTraderApiClient, access_token: str
    ) -> list[CTraderAccount]:
        """Pobiera rachunki i zostawia tylko te z bieżącego środowiska.

        Args:
            client: Uwierzytelnione połączenie.
            access_token: Ważny token użytkownika.

        Returns:
            Lista rachunków.

        Raises:
            CTraderApiError: Gdy API odmówi lub odpowiedź ma zły format.
        """
        body = client.request(
            payload_types.ACCOUNTS_BY_TOKEN_REQ, {"accessToken": access_token}
        )
        accounts = self._parse_accounts(body)
        return [
            item
            for item in accounts
            if item.environment == self._config.environment
        ]

    @staticmethod
    def _parse_accounts(body: dict[str, Any]) -> list[CTraderAccount]:
        """Zamienia odpowiedź API na obiekty rachunków.

        Raises:
            CTraderApiError: Gdy odpowiedź ma nieoczekiwany format.
        """
        try:
            return [
                CTraderAccount(
                    account_id=int(item["ctidTraderAccountId"]),
                    login=int(item.get("traderLogin") or 0),
                    broker_name=str(item.get("brokerTitleShort") or ""),
                    environment="live" if item.get("isLive") else "demo",
                )
                for item in body.get("ctidTraderAccount", [])
            ]
        except (KeyError, TypeError, ValueError, AttributeError):
            raise CTraderApiError("INVALID_RESPONSE") from None

    def _authenticate(
        self,
        client: CTraderApiClient,
        account: CTraderAccount,
        access_token: str,
    ) -> None:
        """Sprawdza dostęp do rachunku i dopiero potem go zapamiętuje.

        Raises:
            CTraderApiError: Gdy cTrader odmówi dostępu do rachunku.
        """
        client.request(
            payload_types.ACCOUNT_AUTH_REQ,
            {
                "ctidTraderAccountId": account.account_id,
                "accessToken": access_token,
            },
        )
        self._sessions.select_account(
            account.account_id,
            account.login,
            account.environment,
            account.broker_name,
        )
