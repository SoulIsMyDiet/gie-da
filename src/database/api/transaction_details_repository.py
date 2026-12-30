"""Odczyt wszystkich danych potrzebnych do widoku szczegółów transakcji.

Moduł tylko czyta istniejące tabele (``transactions``, ``signals``,
``signal_potention``, ``ai_decisions``, ``prompts_revision``,
``verification_prompt_versions``, ``transaction_variants``,
``ai_verification_jobs``, ``ai_verification_attempts``, ``candles_IBKR``).
Niczego nie zapisuje i nie liczy na nowo wyników transakcji.

Liczba zapytań jest stała (nie zależy od liczby decyzji AI ani wariantów),
dzięki czemu nie występuje problem N+1.
"""

# Backend
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

import mysql.connector

from signal_candle_source import CandleSource

# Ile minut świec M1 pokazujemy przed najwcześniejszym punktem transakcji.
CHART_MINUTES_BEFORE = 30

# Ile minut świec M1 pokazujemy po zakończeniu transakcji.
CHART_MINUTES_AFTER = 15

# Okno dla transakcji jeszcze niezakończonej (brak czasu zamknięcia).
CHART_OPEN_TRANSACTION_MINUTES = 120

# Twardy limit okna i liczby świec, aby wykres nigdy nie ładował całej historii.
CHART_MAX_WINDOW_MINUTES = 24 * 60
CHART_MAX_CANDLES = 1700

# Największe przesunięcie strefy zapisane w kolumnie utc_offset_minutes (±14 h);
# pozwala użyć indeksu po surowej kolumnie datetime przed dokładnym filtrem UTC.
CHART_INDEX_MARGIN_MINUTES = 15 * 60


@dataclass
class TransactionDetailsData:
    """Surowe wyniki zapytań, bez żadnych wartości domyślnych zastępujących dane.

    Attributes:
        transaction: Wiersz transakcji z sygnałem, potencjałem i promptem
            algorytmu jako słownik nazwa-kolumny -> wartość z bazy.
        sibling_transactions: Wszystkie transakcje tego samego sygnału.
        ai_decisions: Wszystkie decyzje AI powiązane z sygnałem.
        variants: Zapisane warianty TP/SL tej transakcji.
        verification_job: Zadanie weryfikacji AI sygnału albo None.
        verification_attempts: Próby weryfikacji AI sygnału.
        candles: Świece M1 (UTC) z ograniczonego okna wokół transakcji.
        candle_window: Para (początek, koniec) okna UTC użytego do pobrania świec.
    """

    transaction: dict[str, Any]
    sibling_transactions: list[dict[str, Any]] = field(default_factory=list)
    ai_decisions: list[dict[str, Any]] = field(default_factory=list)
    variants: list[dict[str, Any]] = field(default_factory=list)
    verification_job: dict[str, Any] | None = None
    verification_attempts: list[dict[str, Any]] = field(default_factory=list)
    candles: list[dict[str, Any]] = field(default_factory=list)
    candle_window: tuple[datetime, datetime] | None = None


def _rows_to_dicts(cursor: Any, rows: list[tuple[Any, ...]]) -> list[dict[str, Any]]:
    """Zamienia wiersze kursora na słowniki o nazwach kolumn z zapytania.

    Args:
        cursor: Kursor, który właśnie wykonał zapytanie.
        rows: Wiersze zwrócone przez ``fetchall``.

    Returns:
        Lista słowników; pusta, gdy nie ma wierszy.
    """
    names = [column[0] for column in cursor.description]
    return [dict(zip(names, row)) for row in rows]


def calculate_chart_window(
    transaction: dict[str, Any],
) -> tuple[datetime, datetime]:
    """Wyznacza ograniczone okno czasu UTC świec wokół transakcji.

    Okno zaczyna się ``CHART_MINUTES_BEFORE`` minut przed najwcześniejszym
    znanym punktem (start obliczeń, zamknięcie sygnału albo wejście) i kończy
    ``CHART_MINUTES_AFTER`` minut po zamknięciu. Transakcja bez zamknięcia
    dostaje okno ``CHART_OPEN_TRANSACTION_MINUTES`` od wejścia lub sygnału.

    Args:
        transaction: Słownik transakcji z kolumnami czasu (naiwne UTC).

    Returns:
        Para (początek, koniec) w UTC, nie dłuższa niż
        ``CHART_MAX_WINDOW_MINUTES``.

    Raises:
        ValueError: Gdy transakcja nie ma żadnego znacznika czasu.
    """
    anchors = [
        transaction.get(name)
        for name in ("signal_close_utc", "calculation_start_utc", "opened_at_utc")
        if transaction.get(name) is not None
    ]
    if not anchors:
        raise ValueError("Transakcja nie ma żadnego znacznika czasu.")
    window_start = min(anchors) - timedelta(minutes=CHART_MINUTES_BEFORE)
    closed_at = transaction.get("closed_at_utc")
    if closed_at is not None:
        window_end = closed_at + timedelta(minutes=CHART_MINUTES_AFTER)
    else:
        reference = transaction.get("opened_at_utc") or max(anchors)
        window_end = reference + timedelta(minutes=CHART_OPEN_TRANSACTION_MINUTES)
    longest_end = window_start + timedelta(minutes=CHART_MAX_WINDOW_MINUTES)
    return window_start, min(window_end, longest_end)


class TransactionDetailsRepository:
    """Pobiera dane szczegółów jednej transakcji kilkoma stałymi zapytaniami."""

    def __init__(self, database_settings: dict[str, Any]) -> None:
        """Zapamiętuje ustawienia połączenia z MySQL.

        Args:
            database_settings: Argumenty dla ``mysql.connector.connect``.
        """
        self._database_settings = database_settings

    def fetch(self, transaction_id: int) -> TransactionDetailsData | None:
        """Pobiera komplet danych transakcji.

        Args:
            transaction_id: Identyfikator z tabeli ``transactions`` (to NIE jest
                identyfikator sygnału).

        Returns:
            Dane transakcji albo None, gdy transakcja nie istnieje.

        Raises:
            mysql.connector.Error: Gdy baza jest niedostępna lub zapytanie
                się nie powiedzie; wołający zamienia to na odpowiedź HTTP 503.
        """
        connection = mysql.connector.connect(**self._database_settings)
        try:
            cursor = connection.cursor()
            try:
                transaction = self._fetch_transaction(cursor, transaction_id)
                if transaction is None:
                    return None
                signal_id = transaction["signal_id"]
                transaction["algorithm_prompt"] = self._fetch_algorithm_prompt(
                    cursor, transaction["algorithm_name"]
                )
                data = TransactionDetailsData(transaction=transaction)
                data.sibling_transactions = self._fetch_siblings(cursor, signal_id)
                data.ai_decisions = self._fetch_ai_decisions(cursor, signal_id)
                data.variants = self._fetch_variants(cursor, transaction_id)
                data.verification_job, data.verification_attempts = (
                    self._fetch_verification_history(cursor, signal_id)
                )
                self._attach_candles(cursor, data)
                return data
            finally:
                cursor.close()
        finally:
            connection.close()

    def fetch_signal_transactions(self, signal_id: int) -> list[dict[str, Any]]:
        """Pobiera transakcje powiązane z sygnałem relacją ``transactions.signal_id``.

        Sygnał może mieć wiele transakcji (weryfikator x tryb), a identyfikator
        transakcji jest inny niż identyfikator sygnału.

        Args:
            signal_id: Identyfikator z tabeli ``signals``.

        Returns:
            Lista transakcji; pusta, gdy sygnał nie ma transakcji.

        Raises:
            mysql.connector.Error: Gdy zapytanie do bazy nie powiedzie się.
        """
        connection = mysql.connector.connect(**self._database_settings)
        try:
            cursor = connection.cursor()
            try:
                return self._fetch_siblings(cursor, signal_id)
            finally:
                cursor.close()
        finally:
            connection.close()

    @staticmethod
    def _fetch_transaction(
        cursor: Any, transaction_id: int
    ) -> dict[str, Any] | None:
        """Czyta transakcję razem z sygnałem, potencjałem i promptem algorytmu."""
        cursor.execute(
            """
            SELECT
                t.id AS transaction_id, t.signal_id, t.verifier_id,
                t.`mode` AS mode, t.signal_status, t.ai_decision_status,
                t.open_price, t.stop_loss_price, t.take_profit_price,
                t.true_spread, t.time_to_open, t.time_from_open_to_close,
                t.transaction_status, t.transaction_saldo,
                t.transaction_100zl_deal, t.signal_close_utc,
                t.calculation_start_utc, t.opened_at_utc, t.closed_at_utc,
                s.datetime AS signal_datetime, s.product, s.price AS signal_price,
                s.`signal` AS signal_direction, s.algorithm_name,
                s.signal_parameters, s.ai_decision AS signal_ai_decision,
                s.candles_count, s.source_timestamp, s.candle_source,
                s.transaction_id AS signal_legacy_transaction_id,
                p.saldo_10aggr_candles AS potential_saldo_10,
                p.saldo_20_aggr_candles AS potential_saldo_20,
                p.average_saldo_20_minutes AS potential_average_20,
                p.best_candle_20_minute AS potential_best_candle_20,
                p.`100zl_deal_20` AS potential_deal_20,
                p.saldo_60_aggr_candles AS potential_saldo_60,
                p.average_saldo_60_minutes AS potential_average_60,
                p.best_candle_60_minute AS potential_best_candle_60,
                p.`100zl_deal_60` AS potential_deal_60,
                p.average_spread AS potential_average_spread,
                p.potential_calculated,
                p.signal_id AS potential_signal_id
            FROM `transactions` AS t
            JOIN signals AS s ON s.id = t.signal_id
            LEFT JOIN signal_potention AS p ON p.signal_id = s.id
            WHERE t.id = %s
            """,
            (transaction_id,),
        )
        rows = _rows_to_dicts(cursor, cursor.fetchall())
        return rows[0] if rows else None

    @staticmethod
    def _fetch_algorithm_prompt(cursor: Any, algorithm_name: str | None) -> str | None:
        """Czyta aktualny prompt algorytmu o nazwie zapisanej przy sygnale.

        Osobne zapytanie (bez JOIN po tekście) omija ryzyko konfliktu
        sortowania tekstu między tabelami ``signals`` i ``algorithms``.
        Zwraca None, gdy algorytm nie jest w rejestrze (np. algorytm ręczny).
        """
        if not algorithm_name:
            return None
        cursor.execute(
            """
            SELECT algorithm_prompt.prompt
            FROM algorithms AS a
            JOIN algorithm_prompts AS algorithm_prompt
                ON algorithm_prompt.id = a.prompt_id
            WHERE a.name = %s
            LIMIT 1
            """,
            (algorithm_name,),
        )
        row = cursor.fetchone()
        return None if row is None else row[0]

    @staticmethod
    def _fetch_siblings(cursor: Any, signal_id: int) -> list[dict[str, Any]]:
        """Czyta wszystkie transakcje tego samego sygnału (indeks po signal_id)."""
        cursor.execute(
            """
            SELECT id AS transaction_id, verifier_id, `mode` AS mode,
                   ai_decision_status, transaction_status
            FROM `transactions`
            WHERE signal_id = %s
            ORDER BY verifier_id, `mode`, id
            """,
            (signal_id,),
        )
        return _rows_to_dicts(cursor, cursor.fetchall())

    @staticmethod
    def _fetch_ai_decisions(cursor: Any, signal_id: int) -> list[dict[str, Any]]:
        """Czyta wszystkie decyzje AI sygnału jednym zapytaniem z odpowiedziami."""
        cursor.execute(
            """
            SELECT
                d.id AS decision_id, d.transaction_id, d.`version` AS version,
                d.provider_id, d.model_id, d.ai_name, d.ai_decision, d.ai_pts,
                d.`mode` AS mode, d.verified_at_utc,
                d.ai_decision_reason_msg, d.ai_after_tramsaction_msg,
                v.major_version, v.minor_version,
                r.ai_response,
                t.open_price, t.take_profit_price, t.stop_loss_price,
                t.ai_decision_status, t.transaction_status
            FROM `transactions` AS t
            JOIN ai_decisions AS d ON d.transaction_id = t.id
            LEFT JOIN verification_prompt_versions AS v
                ON v.id = d.prompt_version_id
            LEFT JOIN prompts_revision AS r ON r.ai_decision_id = d.id
            WHERE t.signal_id = %s
            ORDER BY t.verifier_id, t.`mode`, d.transaction_id, d.`version`
            """,
            (signal_id,),
        )
        return _rows_to_dicts(cursor, cursor.fetchall())

    @staticmethod
    def _fetch_variants(cursor: Any, transaction_id: int) -> list[dict[str, Any]]:
        """Czyta zapisane warianty TP/SL (unikalny klucz transaction_id + typ)."""
        cursor.execute(
            """
            SELECT variant_type, tp_change_percent, sl_change_percent,
                   take_profit_price, stop_loss_price, simulation_status,
                   status_reason, exit_reason, same_candle_conflict,
                   time_from_open_to_close, transaction_saldo,
                   transaction_100zl_deal, closed_at_utc, rules_version,
                   calculated_at_utc
            FROM transaction_variants
            WHERE transaction_id = %s
            """,
            (transaction_id,),
        )
        return _rows_to_dicts(cursor, cursor.fetchall())

    @staticmethod
    def _fetch_verification_history(
        cursor: Any, signal_id: int
    ) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
        """Czyta zadanie i próby weryfikacji AI (indeksy po signal_id)."""
        cursor.execute(
            """
            SELECT status, last_error, last_error_type, assigned_provider_id
            FROM ai_verification_jobs
            WHERE signal_id = %s
            """,
            (signal_id,),
        )
        jobs = _rows_to_dicts(cursor, cursor.fetchall())
        cursor.execute(
            """
            SELECT attempt_number, provider_id, model_id, status, error_type,
                   error_message, started_at_utc, completed_at_utc,
                   verification_status, http_status
            FROM ai_verification_attempts
            WHERE signal_id = %s
            ORDER BY started_at_utc, attempt_number
            """,
            (signal_id,),
        )
        return (jobs[0] if jobs else None), _rows_to_dicts(cursor, cursor.fetchall())

    @staticmethod
    def _attach_candles(cursor: Any, data: TransactionDetailsData) -> None:
        """Dołącza świece M1 z ograniczonego okna czasu.

        Świece pochodzą z tabeli brokera zapisanego przy sygnale (IBKR albo
        cTrader), tej samej, z której korzysta tracker transakcji. Czas UTC = ``datetime`` - ``utc_offset_minutes``.
        Zapytanie używa najpierw indeksu po surowym ``datetime``, a dokładny
        filtr UTC stosuje dopiero na wąskim wycinku.
        """
        try:
            window_start, window_end = calculate_chart_window(data.transaction)
        except ValueError:
            return
        data.candle_window = (window_start, window_end)
        margin = timedelta(minutes=CHART_INDEX_MARGIN_MINUTES)
        table = CandleSource.from_value(
            data.transaction.get("candle_source")
        ).table
        cursor.execute(
            f"""
            SELECT DATE_SUB(datetime, INTERVAL utc_offset_minutes MINUTE)
                       AS candle_open_utc,
                   open, high, low, close, bid, ask
            FROM {table}
            WHERE symbol = %s
                AND datetime BETWEEN %s AND %s
                AND DATE_SUB(datetime, INTERVAL utc_offset_minutes MINUTE)
                    BETWEEN %s AND %s
            ORDER BY candle_open_utc
            LIMIT %s
            """,
            (
                data.transaction["product"],
                window_start - margin,
                window_end + margin,
                window_start,
                window_end,
                CHART_MAX_CANDLES,
            ),
        )
        data.candles = _rows_to_dicts(cursor, cursor.fetchall())
