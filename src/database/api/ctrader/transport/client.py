"""Połączenie z serwerem cTrader: wysyłanie żądań i odbiór odpowiedzi."""

# Backend
from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from typing import Any

from websockets.exceptions import WebSocketException
from websockets.sync.client import connect

from . import payload_types

JSON_PORT = 5036
TIMEOUT_SECONDS = 15
# Bez większego limitu długie listy instrumentów nie mieszczą się w 1 MiB.
MAXIMUM_MESSAGE_BYTES = 16 * 1024 * 1024


class CTraderApiError(RuntimeError):
    """Błąd połączenia lub odmowa ze strony cTrader."""

    def __init__(self, error_code: str, description: str = "") -> None:
        """Zapamiętuje kod błędu, aby wywołujący mógł na niego zareagować.

        Args:
            error_code: Kod z API albo własny opis problemu.
            description: Opcjonalne wyjaśnienie od serwera.
        """
        super().__init__(f"cTrader: {error_code} {description}".strip())
        self.error_code = error_code


def _open_websocket(host: str) -> Any:
    """Otwiera szyfrowane połączenie WebSocket.

    Args:
        host: ``demo.ctraderapi.com`` albo ``live.ctraderapi.com``.

    Returns:
        Otwarte połączenie.

    Raises:
        OSError: Gdy serwer jest nieosiągalny.
    """
    return connect(
        f"wss://{host}:{JSON_PORT}",
        open_timeout=TIMEOUT_SECONDS,
        max_size=MAXIMUM_MESSAGE_BYTES,
    )


class CTraderApiClient:
    """Jedno połączenie z API; żądania są wykonywane po kolei."""

    def __init__(
        self,
        environment: str,
        open_connection: Callable[[str], Any] = _open_websocket,
    ) -> None:
        """Łączy się z serwerem właściwym dla środowiska.

        Args:
            environment: ``demo`` albo ``live``.
            open_connection: Fabryka połączeń, podmieniana w testach.

        Raises:
            CTraderApiError: Gdy nie można się połączyć.
        """
        try:
            self._connection = open_connection(f"{environment}.ctraderapi.com")
        except (OSError, WebSocketException) as error:
            raise CTraderApiError(
                "CONNECTION_FAILED", type(error).__name__
            ) from None

    def __enter__(self) -> CTraderApiClient:
        """Pozwala używać klienta w bloku ``with``."""
        return self

    def __exit__(self, *_: object) -> None:
        """Zamyka połączenie po wyjściu z bloku ``with``."""
        self.close()

    def close(self) -> None:
        """Zamyka połączenie."""
        self._connection.close()

    def send_heartbeat(self) -> None:
        """Podtrzymuje połączenie; serwer oczekuje sygnału co około 10 s.

        Raises:
            CTraderApiError: Gdy połączenie zostało zerwane.
        """
        self._send({"payloadType": payload_types.HEARTBEAT_EVENT, "payload": {}})

    def request(self, payload_type: int, payload: dict[str, Any]) -> dict[str, Any]:
        """Wysyła żądanie i czeka na odpowiedź o tym samym identyfikatorze.

        Args:
            payload_type: Numer komunikatu.
            payload: Treść żądania.

        Returns:
            Treść (``payload``) odpowiedzi.

        Raises:
            CTraderApiError: Gdy serwer odmówi, nie odpowie albo zerwie
                połączenie.
        """
        message_id = uuid.uuid4().hex
        self._send(
            {
                "clientMsgId": message_id,
                "payloadType": payload_type,
                "payload": payload,
            }
        )
        while True:
            reply = self._receive()
            # Zdarzenia spontaniczne (np. heartbeat) nie mają naszego ID.
            if reply.get("clientMsgId") != message_id:
                continue
            body = reply.get("payload") or {}
            if reply.get("payloadType") in (
                payload_types.ERROR_RES,
                payload_types.OA_ERROR_RES,
            ):
                raise CTraderApiError(
                    str(body.get("errorCode", "UNKNOWN")),
                    str(body.get("description", "")),
                )
            return body

    def _send(self, message: dict[str, Any]) -> None:
        """Wysyła komunikat jako JSON.

        Args:
            message: Komunikat do wysłania.

        Raises:
            CTraderApiError: Gdy połączenie zostało zerwane.
        """
        try:
            self._connection.send(json.dumps(message))
        except (OSError, WebSocketException) as error:
            raise CTraderApiError(
                "CONNECTION_LOST", type(error).__name__
            ) from None

    def _receive(self) -> dict[str, Any]:
        """Odbiera jeden komunikat.

        Returns:
            Odczytany komunikat.

        Raises:
            CTraderApiError: Gdy upłynął czas, połączenie zerwano lub odpowiedź
                nie jest poprawnym JSON-em.
        """
        try:
            message = json.loads(self._connection.recv(timeout=TIMEOUT_SECONDS))
        except TimeoutError:
            raise CTraderApiError("TIMEOUT") from None
        except (OSError, WebSocketException, ValueError) as error:
            raise CTraderApiError(
                "CONNECTION_LOST", type(error).__name__
            ) from None
        if not isinstance(message, dict):
            raise CTraderApiError("INVALID_RESPONSE")
        return message
