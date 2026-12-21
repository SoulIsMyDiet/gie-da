"""Odczyt i zmiany stanu propozycji rzeczywistych transakcji."""

# Backend
from __future__ import annotations

from decimal import Decimal
from typing import Any, Dict, List, Optional

from real_trading.database import database_cursor, log_event

_COLUMNS = (
    "id, signal_id, transaction_id, filter_id, status, product, direction, "
    "algorithm_name, ai_name, ai_decision, prompt_version, signal_datetime, "
    "sim_entry_price, sim_take_profit, sim_stop_loss, take_profit_distance, "
    "stop_loss_distance, amount_pln, expires_at_utc, decision_note"
)
_KEYS = _COLUMNS.replace(" ", "").split(",")

# Stany, z których wolno podjąć decyzję użytkownika.
_DECIDABLE = "('proposed', 'presented')"


def _row_to_dict(row: Any) -> Dict[str, Any]:
    """Zamienia wiersz propozycji na słownik z tekstowymi wartościami liczb.

    Liczby są przekazywane jako tekst, aby nie tracić dokładności.
    """
    result: Dict[str, Any] = {}
    for key, value in zip(_KEYS, row):
        if value is None:
            result[key] = None
        elif isinstance(value, Decimal):
            result[key] = str(value)
        elif hasattr(value, "isoformat"):
            result[key] = value.isoformat()
        else:
            result[key] = value
    return result


class RealTradeProposalRepository:
    """Zarządza cyklem życia propozycji: pokazanie, odrzucenie, zatwierdzenie."""

    def __init__(self, database_settings: Dict[str, Any]) -> None:
        """Zapamiętuje ustawienia połączenia MySQL."""
        self.database_settings = database_settings

    def list_unpresented(self, limit: int = 20) -> List[Dict[str, Any]]:
        """Zwraca propozycje czekające na pokazanie w oknie (od najstarszej)."""
        return self._list("status = 'proposed'", limit)

    def list_open(self, limit: int = 50) -> List[Dict[str, Any]]:
        """Zwraca propozycje bez decyzji (pokazane i niepokazane)."""
        return self._list(f"status IN {_DECIDABLE}", limit)

    def _list(self, where: str, limit: int) -> List[Dict[str, Any]]:
        """Pobiera propozycje spełniające stały warunek ``where``."""
        with database_cursor(self.database_settings) as (_c, cursor):
            cursor.execute(
                f"SELECT {_COLUMNS} FROM real_trade_proposals "
                f"WHERE {where} AND expires_at_utc >= UTC_TIMESTAMP(6) "
                "ORDER BY id LIMIT %s",
                (limit,),
            )
            return [_row_to_dict(row) for row in cursor.fetchall()]

    def get(self, proposal_id: int) -> Optional[Dict[str, Any]]:
        """Zwraca propozycję albo None."""
        with database_cursor(self.database_settings) as (_c, cursor):
            cursor.execute(
                f"SELECT {_COLUMNS} FROM real_trade_proposals WHERE id = %s",
                (proposal_id,),
            )
            row = cursor.fetchone()
            return _row_to_dict(row) if row else None

    def mark_presented(self, proposal_id: int) -> bool:
        """Zapisuje, że okno z propozycją zostało pokazane (tylko raz).

        :return: True, gdy propozycja była w stanie ``proposed``.
        """
        with database_cursor(self.database_settings) as (_c, cursor):
            cursor.execute(
                "UPDATE real_trade_proposals SET status = 'presented', "
                "presented_at_utc = UTC_TIMESTAMP(6) "
                "WHERE id = %s AND status = 'proposed' "
                "AND expires_at_utc >= UTC_TIMESTAMP(6)",
                (proposal_id,),
            )
            changed = cursor.rowcount == 1
            if changed:
                log_event(cursor, "proposal_presented", proposal_id=proposal_id)
            return changed

    def decline(self, proposal_id: int, note: Optional[str] = None) -> bool:
        """Zapisuje odrzucenie propozycji przyciskiem „Anuluj”.

        :return: True, gdy decyzja została zapisana.
        """
        with database_cursor(self.database_settings) as (_c, cursor):
            cursor.execute(
                "UPDATE real_trade_proposals SET status = 'declined', "
                "decided_at_utc = UTC_TIMESTAMP(6), decision_note = %s "
                f"WHERE id = %s AND status IN {_DECIDABLE}",
                (note[:500] if note else None, proposal_id),
            )
            changed = cursor.rowcount == 1
            if changed:
                log_event(cursor, "proposal_declined", note,
                          proposal_id=proposal_id)
            return changed

    def claim_for_approval(
        self, proposal_id: int, amount_pln: Decimal
    ) -> bool:
        """Atomowo blokuje propozycję do zatwierdzenia.

        Tylko jedno wywołanie może zmienić stan na ``approving``, więc
        podwójne kliknięcie lub drugi klient nie złożą drugiego zlecenia.

        :param amount_pln: Kwota nominalna wpisana w oknie (PLN).
        :return: True, gdy blokada została założona.
        """
        with database_cursor(self.database_settings) as (_c, cursor):
            cursor.execute(
                "UPDATE real_trade_proposals SET status = 'approving', "
                "amount_pln = %s, decided_at_utc = UTC_TIMESTAMP(6) "
                f"WHERE id = %s AND status IN {_DECIDABLE} "
                "AND expires_at_utc >= UTC_TIMESTAMP(6)",
                (amount_pln, proposal_id),
            )
            changed = cursor.rowcount == 1
            if changed:
                log_event(cursor, "proposal_approval_claimed",
                          f"amount_pln={amount_pln}", proposal_id=proposal_id)
            return changed

    def finish_approval(
        self, proposal_id: int, ordered: bool, note: Optional[str] = None
    ) -> bool:
        """Kończy zatwierdzanie: ``ordered`` albo ``rejected``.

        :return: True, gdy propozycja była w stanie ``approving``.
        """
        with database_cursor(self.database_settings) as (_c, cursor):
            cursor.execute(
                "UPDATE real_trade_proposals SET status = %s, "
                "decision_note = %s WHERE id = %s AND status = 'approving'",
                ("ordered" if ordered else "rejected",
                 note[:500] if note else None, proposal_id),
            )
            changed = cursor.rowcount == 1
            if changed:
                log_event(
                    cursor,
                    "proposal_ordered" if ordered else "proposal_rejected",
                    note, proposal_id=proposal_id,
                )
            return changed

    def record_event(
        self,
        event_type: str,
        details: Optional[str],
        proposal_id: Optional[int] = None,
        order_id: Optional[int] = None,
    ) -> None:
        """Dopisuje zdarzenie z klienta (np. odpowiedź IBKR) do dziennika."""
        with database_cursor(self.database_settings) as (_c, cursor):
            log_event(cursor, event_type, details, proposal_id, order_id)
