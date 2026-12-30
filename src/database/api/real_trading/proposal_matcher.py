"""Wyszukiwanie nowych sygnałów spełniających aktywne filtry rzeczywistego handlu."""

# Backend
from __future__ import annotations

import logging
from decimal import Decimal
from typing import Any, Callable, Dict, List, Tuple

from real_trading.database import database_cursor, log_event
from real_trading.filter_repository import RealTradeFilterRepository

logger = logging.getLogger(__name__)

# Buduje warunki SQL z tych samych reguł co widok „Transakcje”.
ConditionBuilder = Callable[
    [Dict[str, List[str]]], Tuple[List[str], List[Any]]
]

# Maksymalna liczba propozycji tworzonych w jednym przebiegu.
MAX_PROPOSALS_PER_CYCLE = 20


def compute_level_distances(
    direction: str,
    entry_price: Decimal,
    take_profit: Decimal,
    stop_loss: Decimal,
) -> Tuple[Decimal, Decimal]:
    """Liczy dodatnie odległości TP i SL od ceny wejścia.

    :param direction: ``long`` albo ``short``.
    :param entry_price: Symulowana cena wejścia.
    :param take_profit: Symulowany Take Profit.
    :param stop_loss: Symulowany Stop Loss.
    :return: Odległości (TP, SL); ujemna wartość oznacza błędny poziom.
    :raises ValueError: Gdy kierunek jest nieznany.
    """
    if direction == "long":
        return take_profit - entry_price, entry_price - stop_loss
    if direction == "short":
        return entry_price - take_profit, stop_loss - entry_price
    raise ValueError("Kierunek sygnału musi mieć wartość long lub short.")


class RealTradeProposalMatcher:
    """Tworzy propozycje dla nowych sygnałów pasujących do aktywnych filtrów."""

    def __init__(
        self,
        database_settings: Dict[str, Any],
        filter_repository: RealTradeFilterRepository,
        from_clause: str,
        condition_builder: ConditionBuilder,
    ) -> None:
        """Zapamiętuje zależności (wstrzykiwane, by uniknąć importu app.py).

        :param database_settings: Ustawienia połączenia MySQL.
        :param filter_repository: Źródło aktywnych filtrów.
        :param from_clause: Klauzula FROM raportu transakcji (aliasy s, t,
            ad, pv, p).
        :param condition_builder: Funkcja zamieniająca filtry na warunki SQL.
        """
        self.database_settings = database_settings
        self.filter_repository = filter_repository
        self.from_clause = from_clause
        self.condition_builder = condition_builder

    def expire_stale_proposals(self) -> int:
        """Oznacza jako wygasłe propozycje bez decyzji po terminie.

        :return: Liczba zmienionych propozycji.
        """
        with database_cursor(self.database_settings) as (_connection, cursor):
            cursor.execute(
                "UPDATE real_trade_proposals SET status = 'expired', "
                "decided_at_utc = UTC_TIMESTAMP(6) "
                "WHERE status IN ('proposed', 'presented') "
                "AND expires_at_utc < UTC_TIMESTAMP(6)"
            )
            return int(cursor.rowcount)

    def create_new_proposals(self) -> int:
        """Przeszukuje nowe sygnały i zapisuje brakujące propozycje.

        Sygnał musi być nowszy niż granica filtra, świeży i mieć transakcję
        w toku. UNIQUE(signal_id) gwarantuje jedną propozycję na sygnał.

        :return: Liczba nowo utworzonych propozycji.
        :raises mysql.connector.Error: Gdy baza odrzuci zapytanie.
        """
        created = 0
        for active_filter in self.filter_repository.list_active():
            try:
                conditions, values = self.condition_builder(
                    active_filter["filters"]
                )
            except ValueError:
                logger.exception(
                    "Filtr %s ma nieprawidłowe kryteria i został pominięty.",
                    active_filter["id"],
                )
                continue
            created += self._create_for_filter(
                active_filter, conditions, values
            )
        return created

    def _create_for_filter(
        self,
        active_filter: Dict[str, Any],
        conditions: List[str],
        values: List[Any],
    ) -> int:
        """Zapisuje propozycje dla jednego filtra.

        :return: Liczba nowych propozycji.
        """
        where_parts = [
            "s.id > %s",
            "s.`signal` IN ('long', 'short')",
            "t.transaction_status IN ('awaiting', 'in progress')",
            "t.signal_close_utc >= "
            "UTC_TIMESTAMP(6) - INTERVAL %s SECOND",
            "NOT EXISTS (SELECT 1 FROM real_trade_proposals rp "
            "WHERE rp.signal_id = s.id)",
            # Sygnały US500 (cTrader) nie tworzą propozycji zleceń IBKR na ES -
            # to inny instrument (kontrakt CFD zamiast futures).
            "NOT (s.product = 'ES' AND s.candle_source = 'CTRADER')",
            *conditions,
        ]
        query_values = [
            active_filter["baseline_signal_id"],
            active_filter["max_signal_age_seconds"],
            *values,
        ]
        created = 0
        with database_cursor(self.database_settings) as (_connection, cursor):
            cursor.execute(
                "SELECT s.id, t.id, s.product, s.`signal`, s.algorithm_name, "
                "s.`datetime`, t.open_price, t.take_profit_price, "
                "t.stop_loss_price, ad.ai_name, ad.ai_decision, "
                "pv.major_version, pv.minor_version "
                f"{self.from_clause} WHERE " + " AND ".join(where_parts) +
                " ORDER BY s.id, t.id LIMIT %s",
                (*query_values, MAX_PROPOSALS_PER_CYCLE),
            )
            candidates = cursor.fetchall()
            for candidate in candidates:
                if self._insert_proposal(cursor, active_filter, candidate):
                    created += 1
        return created

    @staticmethod
    def _insert_proposal(
        cursor: Any, active_filter: Dict[str, Any], candidate: Any
    ) -> bool:
        """Zapisuje jedną propozycję; odległości błędne dają status rejected.

        :return: True, gdy powstał nowy rekord.
        """
        (signal_id, transaction_id, product, direction, algorithm_name,
         signal_datetime, open_price, take_profit, stop_loss, ai_name,
         ai_decision, major_version, minor_version) = candidate
        entry = Decimal(str(open_price))
        tp_distance, sl_distance = compute_level_distances(
            direction, entry, Decimal(str(take_profit)),
            Decimal(str(stop_loss)),
        )
        levels_valid = tp_distance > 0 and sl_distance > 0
        prompt_version = (
            f"{major_version}.{minor_version}"
            if major_version is not None else None
        )
        cursor.execute(
            "INSERT IGNORE INTO real_trade_proposals (signal_id, "
            "transaction_id, filter_id, status, product, direction, "
            "algorithm_name, ai_name, ai_decision, prompt_version, "
            "signal_datetime, sim_entry_price, sim_take_profit, "
            "sim_stop_loss, take_profit_distance, stop_loss_distance, "
            "amount_pln, expires_at_utc, decided_at_utc, decision_note) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, "
            "%s, %s, %s, %s, UTC_TIMESTAMP(6) + INTERVAL %s SECOND, "
            "IF(%s, NULL, UTC_TIMESTAMP(6)), %s)",
            (
                signal_id, transaction_id, active_filter["id"],
                "proposed" if levels_valid else "rejected",
                product, direction, algorithm_name, ai_name, ai_decision,
                prompt_version, signal_datetime, entry, take_profit,
                stop_loss, tp_distance, sl_distance,
                active_filter["default_amount_pln"],
                active_filter["max_signal_age_seconds"], levels_valid,
                None if levels_valid else
                "Nieprawidłowy poziom TP lub SL w symulacji.",
            ),
        )
        if cursor.rowcount != 1:
            return False
        proposal_id = int(cursor.lastrowid)
        log_event(
            cursor,
            "proposal_created" if levels_valid else "proposal_invalid_levels",
            f"signal_id={signal_id}; transaction_id={transaction_id}; "
            f"filter_id={active_filter['id']}",
            proposal_id=proposal_id,
        )
        return True
