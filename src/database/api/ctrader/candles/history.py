"""Pobiera trendbary M1 z serwera, także dla długich zakresów."""

# Backend
from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from ..transport import payload_types
from ..transport.client import CTraderApiClient, CTraderApiError

# Serwer pozwala na 5 żądań historycznych na sekundę.
REQUEST_PAUSE_SECONDS = 0.25
# Jedno żądanie obejmuje najwyżej tydzień świec M1.
WINDOW_MILLISECONDS = 7 * 86_400_000


class TrendbarDownloader:
    """Składa długi zakres z kolejnych, krótkich żądań."""

    def __init__(self, sleep: Callable[[float], None] = time.sleep) -> None:
        """Zapamiętuje funkcję pauzy (w testach podmienianą).

        Args:
            sleep: Funkcja czekająca podaną liczbę sekund.
        """
        self._sleep = sleep

    def download(
        self,
        client: CTraderApiClient,
        account_id: int,
        symbol_id: int,
        from_ms: int,
        to_ms: int,
    ) -> list[dict[str, Any]]:
        """Pobiera wszystkie świece z zakresu, od najnowszych okien wstecz.

        Args:
            client: Połączenie z uwierzytelnionym rachunkiem.
            account_id: Identyfikator rachunku.
            symbol_id: Identyfikator instrumentu.
            from_ms: Początek zakresu (milisekundy UTC).
            to_ms: Koniec zakresu (milisekundy UTC).

        Returns:
            Surowe świece bez powtórzeń, od najstarszej.

        Raises:
            CTraderApiError: Gdy API odmówi lub zwróci złe dane.
        """
        bars: dict[int, dict[str, Any]] = {}
        end = to_ms
        while end > from_ms:
            start = max(from_ms, end - WINDOW_MILLISECONDS)
            body = client.request(
                payload_types.GET_TRENDBARS_REQ,
                {
                    "ctidTraderAccountId": account_id,
                    "symbolId": symbol_id,
                    "period": payload_types.TRENDBAR_PERIOD_M1,
                    "fromTimestamp": start,
                    "toTimestamp": end,
                },
            )
            try:
                page = {
                    int(item["utcTimestampInMinutes"]): item
                    for item in body.get("trendbar", [])
                }
            except (KeyError, TypeError, ValueError, AttributeError):
                raise CTraderApiError("INVALID_RESPONSE") from None
            bars.update(page)
            # Gdy serwer obciął odpowiedź, dociągamy starszą część okna.
            oldest = min(page) * 60_000 if body.get("hasMore") and page else start
            end = min(oldest, end) - 1
            self._sleep(REQUEST_PAUSE_SECONDS)
        return [bars[key] for key in sorted(bars)]
