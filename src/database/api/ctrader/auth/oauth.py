"""Protokół OAuth2 cTrader: adres logowania oraz wymiana i odświeżanie tokenów."""

# Backend
from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field

from ..config import CTraderConfig

AUTHORIZATION_URL = "https://id.ctrader.com/my/settings/openapi/grantingaccess/"
TOKEN_URL = "https://openapi.ctrader.com/apps/token"
# Zakres "accounts" daje tylko odczyt - program nie może składać zleceń.
READ_ONLY_SCOPE = "accounts"
REQUEST_TIMEOUT_SECONDS = 15


class CTraderOAuthError(RuntimeError):
    """Informuje, że cTrader nie wydał lub nie odświeżył tokenów."""


@dataclass(frozen=True)
class CTraderTokens:
    """Para tokenów wraz z chwilą wygaśnięcia (sekundy od epoki UNIX)."""

    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)
    expires_at: float


def _download(url: str) -> bytes:
    """Wykonuje żądanie GET i zwraca treść odpowiedzi.

    Args:
        url: Pełny adres zawierający sekrety; nie wolno go logować.

    Returns:
        Surowa treść odpowiedzi.

    Raises:
        urllib.error.URLError: Gdy serwer jest niedostępny lub zwraca błąd HTTP.
    """
    request = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as reply:
        return reply.read()


class CTraderOAuthClient:
    """Rozmawia z serwerem autoryzacji cTrader."""

    def __init__(
        self,
        config: CTraderConfig,
        download: Callable[[str], bytes] = _download,
        clock: Callable[[], float] = time.time,
    ) -> None:
        """Zapamiętuje konfigurację i zależności podmieniane w testach.

        Args:
            config: Ustawienia aplikacji cTrader.
            download: Funkcja pobierająca treść spod adresu.
            clock: Źródło bieżącego czasu w sekundach.
        """
        self._config = config
        self._download = download
        self._clock = clock

    def authorization_url(self) -> str:
        """Buduje adres strony, na której użytkownik zgadza się na dostęp.

        Returns:
            Adres do otwarcia w przeglądarce (nie zawiera sekretu aplikacji).

        Raises:
            CTraderConfigurationError: Gdy brakuje ustawień aplikacji.
        """
        self._config.require_configured()
        query = urllib.parse.urlencode(
            {
                "client_id": self._config.client_id,
                "redirect_uri": self._config.redirect_uri,
                "scope": READ_ONLY_SCOPE,
                "product": "web",
            }
        )
        return f"{AUTHORIZATION_URL}?{query}"

    def exchange_code(self, code: str) -> CTraderTokens:
        """Wymienia jednorazowy kod z przekierowania na tokeny.

        Args:
            code: Kod ważny około minuty.

        Returns:
            Nowe tokeny.

        Raises:
            CTraderOAuthError: Gdy serwer odrzuci kod lub jest niedostępny.
        """
        return self._request_tokens(
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": self._config.redirect_uri,
            }
        )

    def refresh(self, refresh_token: str) -> CTraderTokens:
        """Odświeża wygasający access token.

        Args:
            refresh_token: Ostatnio otrzymany refresh token.

        Returns:
            Nowe tokeny (refresh token również się zmienia).

        Raises:
            CTraderOAuthError: Gdy serwer odrzuci token lub jest niedostępny.
        """
        return self._request_tokens(
            {"grant_type": "refresh_token", "refresh_token": refresh_token}
        )

    def _request_tokens(self, parameters: dict[str, str | None]) -> CTraderTokens:
        """Wysyła żądanie tokenów i sprawdza odpowiedź.

        Args:
            parameters: Parametry zależne od rodzaju żądania.

        Returns:
            Odczytane tokeny.

        Raises:
            CTraderOAuthError: Gdy odpowiedź nie zawiera poprawnych tokenów.
        """
        self._config.require_configured()
        query = urllib.parse.urlencode(
            {
                **parameters,
                "client_id": self._config.client_id,
                "client_secret": self._config.client_secret,
            }
        )
        requested_at = self._clock()
        try:
            body = json.loads(self._download(f"{TOKEN_URL}?{query}"))
        except (urllib.error.URLError, OSError, ValueError) as error:
            # "from None": pierwotny wyjątek może przechowywać adres z sekretem.
            raise CTraderOAuthError(
                "Serwer autoryzacji cTrader nie odpowiedział poprawnie "
                f"({type(error).__name__})."
            ) from None
        if not isinstance(body, dict) or body.get("errorCode"):
            code = body.get("errorCode") if isinstance(body, dict) else "?"
            raise CTraderOAuthError(f"cTrader odrzucił autoryzację: {code}.")
        try:
            return CTraderTokens(
                access_token=str(body["accessToken"]),
                refresh_token=str(body["refreshToken"]),
                expires_at=requested_at + float(body["expiresIn"]),
            )
        except (KeyError, TypeError, ValueError):
            raise CTraderOAuthError(
                "Odpowiedź autoryzacji cTrader nie zawiera tokenów."
            ) from None
