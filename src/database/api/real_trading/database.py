"""Wspólne pomocnicze funkcje dostępu do bazy dla modułu rzeczywistego handlu."""

# Backend
from __future__ import annotations

from contextlib import contextmanager
from typing import Any, Dict, Iterator, Optional, Tuple

import mysql.connector


@contextmanager
def database_cursor(
    database_settings: Dict[str, Any],
) -> Iterator[Tuple[Any, Any]]:
    """Otwiera połączenie i kursor, a na końcu zawsze je zamyka.

    Zmiany są zatwierdzane po udanym bloku, a przy wyjątku wycofywane.

    :param database_settings: Ustawienia połączenia MySQL.
    :yield: Para (połączenie, kursor).
    :raises mysql.connector.Error: Gdy połączenie lub zapis się nie powiodą.
    """
    connection = mysql.connector.connect(**database_settings)
    try:
        cursor = connection.cursor()
        try:
            yield connection, cursor
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            cursor.close()
    finally:
        connection.close()


def log_event(
    cursor: Any,
    event_type: str,
    details: Optional[str] = None,
    proposal_id: Optional[int] = None,
    order_id: Optional[int] = None,
) -> None:
    """Dopisuje zdarzenie do dziennika ``real_trade_events``.

    Nie wolno przekazywać haseł ani kodów weryfikacyjnych.

    :param cursor: Otwarty kursor MySQL.
    :param event_type: Krótka nazwa zdarzenia.
    :param details: Opis lub odpowiedź IBKR (obcinana do 4000 znaków).
    :param proposal_id: Powiązana propozycja.
    :param order_id: Powiązane zlecenie.
    """
    cursor.execute(
        "INSERT INTO real_trade_events "
        "(proposal_id, order_id, event_type, details) VALUES (%s, %s, %s, %s)",
        (
            proposal_id,
            order_id,
            event_type[:64],
            details[:4000] if details is not None else None,
        ),
    )
