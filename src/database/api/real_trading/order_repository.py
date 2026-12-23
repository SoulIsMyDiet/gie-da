"""Zapis zleceń IBKR, ich statusów i realizacji (rzeczywisty handel)."""

# Backend
from __future__ import annotations

from decimal import Decimal
from typing import Any, Dict, List, Optional

import mysql.connector

from real_trading.database import database_cursor, log_event
from real_trading.schema import ORDER_STATUSES

# Statusy zleceń, które mogą jeszcze się zmienić i wymagają uzgodnienia z IBKR.
UNRESOLVED_STATUSES = (
    "submitting", "sent", "accepted", "working", "partially_filled",
    "unknown",
)

# Statusy końcowe: późniejsze, opóźnione komunikaty ich nie cofają.
FINAL_STATUSES = ("filled", "cancelled", "rejected")

# Kolejność kolumn tabeli uzgadniania (musi pasować do klienta C++).
OPEN_ORDER_COLUMNS = (
    "id", "proposal_id", "order_ref", "status", "entry_order_id",
    "submitted_at_utc",
)


def _ms_to_us(milliseconds: Optional[int]) -> Optional[int]:
    """Zamienia milisekundy epoki UTC na mikrosekundy (None zostaje None)."""
    return None if milliseconds is None else int(milliseconds) * 1000


class OrderAlreadyExistsError(Exception):
    """Dla tej propozycji istnieje już zlecenie (ochrona przed duplikatem)."""


class RealTradeOrderRepository:
    """Zarządza zleceniami i realizacjami; wszystkie operacje są idempotentne."""

    def __init__(self, database_settings: Dict[str, Any]) -> None:
        """Zapamiętuje ustawienia połączenia MySQL."""
        self.database_settings = database_settings

    def create_order(self, proposal_id: int, fields: Dict[str, Any]) -> int:
        """Zapisuje zlecenie w stanie ``submitting`` PRZED wysyłką do IBKR.

        UNIQUE(proposal_id) i UNIQUE(order_ref) gwarantują, że jedna
        propozycja nie wygeneruje drugiego zlecenia.

        :param fields: Dane zlecenia (kwoty jako Decimal lub tekst).
        :return: Identyfikator nowego zlecenia.
        :raises OrderAlreadyExistsError: Gdy zlecenie już istnieje.
        """
        try:
            with database_cursor(self.database_settings) as (_c, cursor):
                cursor.execute(
                    "INSERT INTO real_trade_orders (proposal_id, environment, "
                    "account_id, order_ref, entry_order_id, "
                    "take_profit_order_id, stop_loss_order_id, status, "
                    "amount_pln, fx_rate_to_pln, currency, quantity, "
                    "planned_entry_price, contract_multiplier, "
                    "entry_limit_price, take_profit_price, stop_loss_price, "
                    "quote_bid, quote_ask, quote_received_at_utc) VALUES "
                    "(%s, %s, %s, %s, %s, %s, %s, 'submitting', %s, %s, %s, "
                    "%s, %s, %s, %s, %s, %s, %s, %s, "
                    "DATE_ADD('1970-01-01 00:00:00.000000', "
                    "INTERVAL %s MICROSECOND))",
                    (
                        proposal_id, fields["environment"],
                        fields["account_id"], fields["order_ref"],
                        fields["entry_order_id"],
                        fields["take_profit_order_id"],
                        fields["stop_loss_order_id"], fields["amount_pln"],
                        fields.get("fx_rate_to_pln"), fields["currency"],
                        fields["quantity"], fields.get("planned_entry_price"),
                        fields.get("contract_multiplier"),
                        fields["entry_limit_price"],
                        fields["take_profit_price"],
                        fields["stop_loss_price"], fields.get("quote_bid"),
                        fields.get("quote_ask"),
                        _ms_to_us(fields.get("quote_received_at_ms")),
                    ),
                )
                order_id = cursor.lastrowid
                if not order_id:
                    raise mysql.connector.Error("Brak identyfikatora zlecenia.")
                log_event(
                    cursor, "order_created", fields["order_ref"],
                    proposal_id=proposal_id, order_id=order_id,
                )
                return int(order_id)
        except mysql.connector.IntegrityError as error:
            if getattr(error, "errno", None) == 1062:
                raise OrderAlreadyExistsError(
                    "Dla tej propozycji zlecenie już istnieje."
                ) from error
            raise

    def update_status(
        self,
        order_ref: str,
        status: str,
        ib_status: Optional[str] = None,
        filled_quantity: Optional[Decimal] = None,
        perm_id: Optional[int] = None,
        error_text: Optional[str] = None,
        mark_submitted: bool = False,
    ) -> bool:
        """Zmienia status zlecenia, nie cofając statusów końcowych.

        :param order_ref: Referencja zlecenia (``GD-<id propozycji>``).
        :param status: Jedna z wartości ``ORDER_STATUSES``.
        :param mark_submitted: Zapisuje czas wysyłki do IBKR.
        :return: True, gdy zlecenie istnieje.
        :raises ValueError: Gdy status jest nieznany.
        """
        if status not in ORDER_STATUSES:
            raise ValueError(f"Nieznany status zlecenia: {status}")
        with database_cursor(self.database_settings) as (_c, cursor):
            cursor.execute(
                "SELECT id, proposal_id, status FROM real_trade_orders "
                "WHERE order_ref = %s FOR UPDATE",
                (order_ref,),
            )
            row = cursor.fetchone()
            if row is None:
                return False
            order_id, proposal_id, current = row
            # Status końcowy zmieniamy tylko na inny końcowy z pełniejszą
            # informacją (np. filled po partially_filled nie jest cofane).
            apply_status = not (current in FINAL_STATUSES and status != current)
            cursor.execute(
                "UPDATE real_trade_orders SET "
                "status = IF(%s, %s, status), "
                "ib_status = COALESCE(%s, ib_status), "
                "filled_quantity = GREATEST(filled_quantity, "
                "COALESCE(%s, filled_quantity)), "
                "entry_perm_id = COALESCE(%s, entry_perm_id), "
                "last_error = COALESCE(%s, last_error), "
                "submitted_at_utc = IF(%s AND submitted_at_utc IS NULL, "
                "UTC_TIMESTAMP(6), submitted_at_utc) "
                "WHERE id = %s",
                (
                    apply_status, status, ib_status, filled_quantity,
                    perm_id, error_text[:500] if error_text else None,
                    mark_submitted, order_id,
                ),
            )
            log_event(
                cursor, "order_status",
                f"{status}; ib={ib_status}; filled={filled_quantity}; "
                f"error={error_text}",
                proposal_id=proposal_id, order_id=order_id,
            )
            return True

    def add_execution(self, order_ref: str, fields: Dict[str, Any]) -> bool:
        """Zapisuje realizację z IBKR; powtórzony ``exec_id`` jest pomijany.

        Rola (wejście, TP, SL) jest ustalana po identyfikatorze zlecenia IBKR.

        :return: True, gdy zlecenie o tej referencji istnieje.
        """
        with database_cursor(self.database_settings) as (_c, cursor):
            cursor.execute(
                "SELECT id, proposal_id, entry_order_id, "
                "take_profit_order_id, stop_loss_order_id "
                "FROM real_trade_orders WHERE order_ref = %s",
                (order_ref,),
            )
            row = cursor.fetchone()
            if row is None:
                return False
            order_id, proposal_id, entry_id, tp_id, sl_id = row
            ib_order_id = fields.get("ib_order_id")
            role = "other"
            if ib_order_id is not None:
                role = {entry_id: "entry", tp_id: "take_profit",
                        sl_id: "stop_loss"}.get(ib_order_id, "other")
            cursor.execute(
                "INSERT IGNORE INTO real_trade_executions (order_id, exec_id, "
                "ib_order_id, role, side, quantity, price, executed_at_utc) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, "
                "DATE_ADD('1970-01-01 00:00:00.000000', "
                    "INTERVAL %s MICROSECOND))",
                (
                    order_id, fields["exec_id"], ib_order_id, role,
                    fields["side"], fields["quantity"], fields["price"],
                    _ms_to_us(fields["executed_at_ms"]),
                ),
            )
            if cursor.rowcount == 1:
                log_event(
                    cursor, "execution",
                    f"{fields['exec_id']} {fields['side']} "
                    f"{fields['quantity']} @ {fields['price']}",
                    proposal_id=proposal_id, order_id=order_id,
                )
            return True

    def set_commission(
        self, exec_id: str, commission: Decimal, currency: str
    ) -> bool:
        """Dopisuje prowizję do wcześniej zapisanej realizacji.

        :return: False, gdy realizacja jeszcze nie istnieje (klient ponowi).
        """
        with database_cursor(self.database_settings) as (_c, cursor):
            cursor.execute(
                "UPDATE real_trade_executions SET commission = %s, "
                "commission_currency = %s WHERE exec_id = %s",
                (commission, currency[:8], exec_id),
            )
            if cursor.rowcount == 1:
                return True
            cursor.execute(
                "SELECT 1 FROM real_trade_executions WHERE exec_id = %s",
                (exec_id,),
            )
            return cursor.fetchone() is not None

    def list_unresolved(self) -> List[Dict[str, Any]]:
        """Zwraca zlecenia, których stan trzeba uzgodnić z IBKR po starcie."""
        statuses = ", ".join(f"'{item}'" for item in UNRESOLVED_STATUSES)
        with database_cursor(self.database_settings) as (_c, cursor):
            cursor.execute(
                "SELECT id, proposal_id, order_ref, status, entry_order_id, "
                "TIMESTAMPDIFF(SECOND, created_at_utc, "
                "UTC_TIMESTAMP(6)) FROM real_trade_orders "
                f"WHERE status IN ({statuses}) ORDER BY id"
            )
            return [
                {
                    "id": row[0], "proposal_id": row[1], "order_ref": row[2],
                    "status": row[3], "entry_order_id": row[4],
                    "age_seconds": int(row[5]) if row[5] is not None else 0,
                }
                for row in cursor.fetchall()
            ]
