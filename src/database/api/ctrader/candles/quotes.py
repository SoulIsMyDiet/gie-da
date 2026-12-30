"""Pamięta ostatnie BID/ASK każdej minuty (z notowań na żywo)."""

# Backend
from __future__ import annotations

from decimal import Decimal
from typing import Any

from ..transport import payload_types

PRICE_SCALE = Decimal(100_000)
REMEMBERED_MINUTES = 10


class SpotQuoteBook:
    """Notowania z serwera zamienia na BID/ASK dla świecy danej minuty."""

    def __init__(self) -> None:
        """Tworzy pustą księgę notowań."""
        self._latest: dict[int, dict[str, Decimal]] = {}
        self._minutes: dict[int, dict[int, tuple[Decimal, Decimal]]] = {}

    def handle_event(self, message: dict[str, Any]) -> None:
        """Przyjmuje zdarzenie z połączenia; inne niż notowania pomija.

        Serwer wysyła tylko zmienione strony ceny, dlatego pamiętamy obie.
        Uszkodzone zdarzenie jest ignorowane - świeca zostanie bez spreadu.

        Args:
            message: Komunikat z serwera.
        """
        if message.get("payloadType") != payload_types.SPOT_EVENT:
            return
        try:
            body = message["payload"]
            symbol_id = int(body["symbolId"])
            minute = int(body["timestamp"]) // 60_000
            latest = self._latest.setdefault(symbol_id, {})
            for side in ("bid", "ask"):
                if side in body:
                    latest[side] = Decimal(int(body[side])) / PRICE_SCALE
        except (KeyError, TypeError, ValueError):
            return
        if "bid" in latest and "ask" in latest:
            minutes = self._minutes.setdefault(symbol_id, {})
            minutes[minute] = (latest["bid"], latest["ask"])
            for old in [k for k in minutes if k <= minute - REMEMBERED_MINUTES]:
                del minutes[old]

    def quote_for(
        self, symbol_id: int, minute: int
    ) -> tuple[Decimal | None, Decimal | None]:
        """Zwraca BID/ASK obowiązujące w podanej minucie.

        Serwer wysyła notowanie tylko po zmianie ceny, więc dla cichej minuty
        używamy ostatniego z maksymalnie 10 poprzednich minut.

        Args:
            symbol_id: Identyfikator instrumentu.
            minute: Numer minuty od 1970 roku (początek świecy).

        Returns:
            Para ``(bid, ask)`` albo ``(None, None)``.
        """
        known = self._minutes.get(symbol_id, {})
        usable = [
            k for k in known if minute - REMEMBERED_MINUTES < k <= minute
        ]
        return known[max(usable)] if usable else (None, None)
