"""Odczyt danych do widoku „Porównanie LIVE / Symulacja” (Backend)."""

# Backend
from __future__ import annotations

from collections import defaultdict
from typing import Any, Dict, List, Mapping, Optional, Tuple

from real_trading.comparison import (
    apply_computed_filters,
    build_comparison_row,
    build_summary,
)
from real_trading.database import database_cursor

MAX_TABLE_ROWS = 500
_ALLOWED_ENVIRONMENTS = {"live", "paper"}
_ALLOWED_DIRECTIONS = {"LONG", "SHORT"}


class ComparisonRepository:
    """Łączy zlecenia LIVE z symulowanymi transakcjami po identyfikatorach.

    Powiązanie idzie wyłącznie przez ``real_trade_proposals.transaction_id``
    (to samo ID sygnału i transakcji, które zapisano przy tworzeniu
    propozycji) – bez dopasowywania po godzinie lub instrumencie.
    """

    def __init__(self, database_settings: Dict[str, Any]) -> None:
        """:param database_settings: Ustawienia połączenia MySQL."""
        self._database_settings = database_settings

    def _build_where(
        self, filters: Mapping[str, Optional[str]]
    ) -> Tuple[str, List[Any]]:
        """Buduje bezpieczną (parametryzowaną) klauzulę WHERE.

        :param filters: Filtry SQL: ``date_from``, ``date_to``, ``algorithm``,
            ``product``, ``direction``, ``environment``.
        :return: Para (tekst WHERE, parametry).
        :raises ValueError: Gdy kierunek lub środowisko są niepoprawne.
        """
        clauses: List[str] = []
        parameters: List[Any] = []
        if filters.get("date_from"):
            clauses.append("p.signal_datetime >= %s")
            parameters.append(filters["date_from"] + " 00:00:00")
        if filters.get("date_to"):
            clauses.append("p.signal_datetime <= %s")
            parameters.append(filters["date_to"] + " 23:59:59.999999")
        if filters.get("algorithm"):
            clauses.append("p.algorithm_name = %s")
            parameters.append(filters["algorithm"])
        if filters.get("product"):
            clauses.append("p.product = %s")
            parameters.append(filters["product"])
        direction = (filters.get("direction") or "").upper()
        if direction:
            if direction not in _ALLOWED_DIRECTIONS:
                raise ValueError("Nieprawidłowy kierunek transakcji.")
            clauses.append("UPPER(p.direction) = %s")
            parameters.append(direction)
        environment = (filters.get("environment") or "").lower()
        if environment:
            if environment not in _ALLOWED_ENVIRONMENTS:
                raise ValueError("Nieprawidłowe środowisko.")
            clauses.append("LOWER(o.environment) = %s")
            parameters.append(environment)
        return (" WHERE " + " AND ".join(clauses)) if clauses else "", parameters

    def load(
        self, filters: Mapping[str, Optional[str]]
    ) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
        """Zwraca wszystkie wiersze porównania i podsumowanie.

        Filtry działają na wszystkich rekordach; dopiero wywołujący może
        ograniczyć liczbę wierszy pokazanych w tabeli.

        :param filters: Filtry z endpointu.
        :return: Para (wiersze od najnowszych, podsumowanie).
        :raises ValueError: Gdy filtr ma niepoprawną wartość.
        :raises mysql.connector.Error: Gdy odczyt z bazy się nie powiedzie.
        """
        where, parameters = self._build_where(filters)
        with database_cursor(self._database_settings) as (_, cursor):
            cursor.execute(
                "SELECT o.id, o.status, o.environment, o.currency, "
                "o.quantity, o.planned_entry_price, o.contract_multiplier, "
                "o.entry_limit_price, "
                "o.fx_rate_to_pln, o.take_profit_price, o.stop_loss_price, "
                "o.amount_pln, p.signal_id, p.transaction_id, p.product, "
                "p.direction, p.algorithm_name, p.signal_datetime, "
                "p.sim_take_profit, p.sim_stop_loss, t.id, "
                "t.open_price, t.transaction_status, t.transaction_saldo "
                "FROM real_trade_orders o "
                "JOIN real_trade_proposals p ON p.id = o.proposal_id "
                "LEFT JOIN transactions t ON t.id = p.transaction_id"
                + where + " ORDER BY p.signal_datetime DESC, o.id DESC",
                parameters,
            )
            names = (
                "order_id", "status", "environment", "currency", "quantity",
                "planned_entry_price", "contract_multiplier",
                "entry_limit_price", "fx_rate_to_pln",
                "take_profit_price", "stop_loss_price", "amount_pln",
                "signal_id", "transaction_id", "product", "direction",
                "algorithm_name", "signal_datetime", "sim_take_profit",
                "sim_stop_loss", "sim_transaction_row", "sim_open_price",
                "sim_status", "sim_saldo",
            )
            records = [dict(zip(names, row)) for row in cursor.fetchall()]
            executions: Dict[int, List[Dict[str, Any]]] = defaultdict(list)
            if records:
                placeholders = ", ".join(["%s"] * len(records))
                cursor.execute(
                    "SELECT order_id, role, quantity, price, commission, "
                    "commission_currency FROM real_trade_executions "
                    f"WHERE order_id IN ({placeholders})",
                    [record["order_id"] for record in records],
                )
                for order_id, role, quantity, price, commission, currency in \
                        cursor.fetchall():
                    executions[order_id].append({
                        "role": role, "quantity": quantity, "price": price,
                        "commission": commission,
                        "commission_currency": currency,
                    })
        rows = [
            build_comparison_row(record, executions[record["order_id"]])
            for record in records
        ]
        rows = apply_computed_filters(rows, filters)
        return rows, build_summary(rows)
