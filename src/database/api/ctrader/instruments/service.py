"""Sprawdza w cTrader, które zmapowane instrumenty są dostępne."""

# Backend
from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Any

from ..transport import payload_types
from ..transport.client import CTraderApiClient, CTraderApiError
from ..transport.connector import CTraderConnector
from .mapping import INSTRUMENT_MAPPINGS, InstrumentMapping


@dataclass(frozen=True)
class CTraderInstrument:
    """Instrument programu uzupełniony o dane z serwera.

    Attributes:
        mapping: Powiązanie nazw.
        symbol_id: Identyfikator w cTrader albo ``None``, gdy niedostępny.
        digits: Liczba miejsc po przecinku w cenie.
    """

    mapping: InstrumentMapping
    symbol_id: int | None = None
    digits: int | None = None

    @property
    def available(self) -> bool:
        """Czy można pobierać świece tego instrumentu."""
        return self.symbol_id is not None


class CTraderSymbolService:
    """Pobiera listę symboli i pamięta ją, aby nie pytać serwera ponownie."""

    def __init__(self, connector: CTraderConnector) -> None:
        """Zapamiętuje sposób łączenia się z serwerem.

        Args:
            connector: Tworzy uwierzytelnione połączenie.
        """
        self._connector = connector
        self._lock = threading.Lock()
        self._cache: tuple[int, list[CTraderInstrument]] | None = None

    def list_instruments(self) -> list[CTraderInstrument]:
        """Zwraca wszystkie zmapowane instrumenty (także niedostępne).

        Returns:
            Instrumenty w kolejności z tabeli mapowania.

        Raises:
            CTraderAuthorizationRequiredError: Gdy brak autoryzacji lub
                rachunku.
            CTraderApiError: Gdy API odmówi lub zwróci złe dane.
        """
        client, session = self._connector.account_connection()
        with client:
            return self.instruments_for(client, int(session.account_id or 0))

    def instruments_for(
        self, client: CTraderApiClient, account_id: int
    ) -> list[CTraderInstrument]:
        """Jak ``list_instruments``, ale korzysta z otwartego połączenia.

        Args:
            client: Połączenie z uwierzytelnionym rachunkiem.
            account_id: Identyfikator rachunku.

        Returns:
            Instrumenty z pamięci lub świeżo pobrane.

        Raises:
            CTraderApiError: Gdy API odmówi lub zwróci złe dane.
        """
        with self._lock:
            if self._cache is None or self._cache[0] != account_id:
                self._cache = (account_id, self._load(client, account_id))
            return list(self._cache[1])

    def _load(
        self, client: CTraderApiClient, account_id: int
    ) -> list[CTraderInstrument]:
        """Pobiera dwoma żądaniami identyfikatory i precyzję cen.

        Args:
            client: Połączenie z uwierzytelnionym rachunkiem.
            account_id: Identyfikator rachunku.

        Returns:
            Uzupełnione instrumenty.

        Raises:
            CTraderApiError: Gdy odpowiedź ma nieoczekiwany format.
        """
        symbols = client.request(
            payload_types.SYMBOLS_LIST_REQ,
            {"ctidTraderAccountId": account_id},
        )
        ids = self._ids_by_name(symbols)
        wanted = [
            ids[item.ctrader_name]
            for item in INSTRUMENT_MAPPINGS
            if item.ctrader_name in ids
        ]
        details = client.request(
            payload_types.SYMBOL_BY_ID_REQ,
            {"ctidTraderAccountId": account_id, "symbolId": wanted},
        )
        digits = self._digits_by_id(details)
        return [
            CTraderInstrument(
                item, ids[item.ctrader_name], digits[ids[item.ctrader_name]]
            )
            if item.ctrader_name in ids and ids[item.ctrader_name] in digits
            else CTraderInstrument(item)
            for item in INSTRUMENT_MAPPINGS
        ]

    @staticmethod
    def _ids_by_name(body: dict[str, Any]) -> dict[str, int]:
        """Zwraca włączone symbole jako słownik nazwa → identyfikator.

        Raises:
            CTraderApiError: Gdy odpowiedź ma nieoczekiwany format.
        """
        try:
            return {
                str(item["symbolName"]): int(item["symbolId"])
                for item in body.get("symbol", [])
                if item.get("enabled", True)
            }
        except (KeyError, TypeError, ValueError, AttributeError):
            raise CTraderApiError("INVALID_RESPONSE") from None

    @staticmethod
    def _digits_by_id(body: dict[str, Any]) -> dict[int, int]:
        """Zwraca słownik identyfikator → liczba miejsc po przecinku.

        Raises:
            CTraderApiError: Gdy odpowiedź ma nieoczekiwany format.
        """
        try:
            return {
                int(item["symbolId"]): int(item["digits"])
                for item in body.get("symbol", [])
            }
        except (KeyError, TypeError, ValueError, AttributeError):
            raise CTraderApiError("INVALID_RESPONSE") from None
