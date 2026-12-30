"""Aktualizuje stan hipotetycznych transakcji na podstawie zamkniętych świec M1."""

# Backend
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Protocol, Sequence

from signal_candle_source import CandleSource
from transaction_candle_selector import (
    DecisiveCandleSelector,
    TransactionCandle,
)
from transaction_simulation_rules import (
    BALANCE_QUANTUM,  # noqa: F401  (zachowane dla zgodności importów)
    calculate_balance,
    calculate_deal_value,
    exit_levels_touched,
)
from transaction_start_time import market_candle_exists


class CandleLike(Protocol):
    """Minimalne dane świecy wymagane do śledzenia pozycji."""

    symbol: str
    datetime: datetime
    high: Decimal
    low: Decimal


class TransactionTracker:
    """Otwiera oczekujące pozycje i zamyka je po osiągnięciu SL albo TP.

    Jeden obiekt liczy wyłącznie na świecach jednego brokera i zmienia tylko
    transakcje sygnałów z tego samego źródła - świece nigdy się nie mieszają.
    """

    def __init__(self, source: CandleSource = CandleSource.IBKR) -> None:
        """Zapamiętuje brokera, którego świece i sygnały będą przetwarzane.

        Args:
            source: Źródło świec; domyślnie IBKR (dane historyczne).
        """
        self._source = source
        self._candle_selector = DecisiveCandleSelector(source)

    def process_candles(
        self, cursor: Any, candles: Sequence[CandleLike]
    ) -> None:
        """Aktualizuje transakcje instrumentów, dla których przyszły świece.

        Ceny nie są brane z przekazanych świec, tylko z całej historii w bazie,
        żeby nie pominąć świec dosłanych po przerwie.

        Args:
            cursor: Kursor MySQL należący do bieżącej transakcji bazy.
            candles: Świece M1 już zapisane w tabeli źródła.

        Raises:
            ValueError: Gdy zapisane parametry transakcji są błędne.
            mysql.connector.Error: Gdy zapytanie lub aktualizacja bazy nie powiedzie się.
        """
        self._process_open_transactions(
            cursor, sorted({candle.symbol for candle in candles})
        )

    def catch_up(
        self, cursor: Any, symbols: Sequence[str] | None = None
    ) -> list[str]:
        """Nadrabia otwarte transakcje bez czekania na nową świecę.

        Args:
            cursor: Kursor MySQL należący do bieżącej transakcji bazy.
            symbols: Instrumenty albo ``None`` (wszystkie z otwartymi pozycjami).

        Returns:
            Instrumenty, które zostały sprawdzone.

        Raises:
            ValueError: Gdy zapisane parametry transakcji są błędne.
            mysql.connector.Error: Gdy zapytanie lub aktualizacja bazy nie powiedzie się.
        """
        if symbols is None:
            cursor.execute(
                f"""
                SELECT DISTINCT s.product
                FROM `transactions` AS t
                JOIN signals AS s ON s.id = t.signal_id
                WHERE s.candle_source = '{self._source.value}'
                    AND t.transaction_status IN ('awaiting', 'in progress')
                """
            )
            symbols = [row[0] for row in cursor.fetchall()]
        names = sorted(set(symbols))
        self._process_open_transactions(cursor, names)
        return names

    def process_historical_candles(
        self,
        cursor: Any,
        symbol: str,
        signal_close_utc: datetime,
        *,
        require_start_candle: bool = False,
    ) -> None:
        """Odtwarza świece zapisane po sygnale, zanim powstały rekordy transakcji.

        Args:
            cursor: Kursor MySQL należący do bieżącej transakcji bazy.
            symbol: Symbol instrumentu z sygnału.
            signal_close_utc: Dla starych transakcji czas zamknięcia sygnału,
                a dla nowych GER30/ES czas początku obliczeń, zawsze UTC.
            require_start_candle: Czy wymagać świecy z dokładnym timestampem
                początku obliczeń.

        Raises:
            ValueError: Gdy czas sygnału nie zawiera strefy czasowej.
            mysql.connector.Error: Gdy odczyt świec z bazy nie powiedzie się.
        """
        if (
            signal_close_utc.tzinfo is None
            or signal_close_utc.utcoffset() is None
        ):
            raise ValueError("Czas sygnału musi zawierać strefę czasową.")
        cutoff = signal_close_utc.astimezone(timezone.utc).replace(tzinfo=None)
        if require_start_candle and not market_candle_exists(
            cursor, symbol, cutoff, self._source
        ):
            return
        self._process_open_transactions(cursor, [symbol])

    def _fetch_historical_candles(
        self,
        cursor: Any,
        symbol: str,
        cutoff_utc: datetime,
    ) -> list[TransactionCandle]:
        """Pobiera świece instrumentu od wskazanego czasu UTC w kolejności."""
        cursor.execute(
            f"""
            SELECT datetime, utc_offset_minutes, high, low
            FROM {self._source.table}
            WHERE symbol = %s
                AND DATE_SUB(datetime, INTERVAL utc_offset_minutes MINUTE) >= %s
            ORDER BY DATE_SUB(datetime, INTERVAL utc_offset_minutes MINUTE)
            """,
            (symbol, cutoff_utc),
        )
        return [
            TransactionCandle(
                symbol=symbol,
                datetime=local_datetime.replace(
                    tzinfo=timezone(timedelta(minutes=int(offset_minutes)))
                ).astimezone(timezone.utc),
                high=Decimal(str(high)),
                low=Decimal(str(low)),
            )
            for local_datetime, offset_minutes, high, low in cursor.fetchall()
        ]

    def recalculate_transactions(
        self,
        cursor: Any,
        repaired_candles: Sequence[CandleLike],
    ) -> None:
        """Ponownie przetwarza transakcje, na które wpłynęła uzupełniona luka.

        Args:
            cursor: Kursor MySQL należący do bieżącej transakcji bazy.
            repaired_candles: Świece, które wcześniej były oznaczone jako brakujące.

        Raises:
            ValueError: Gdy zapisane parametry transakcji są błędne.
            mysql.connector.Error: Gdy odczyt lub aktualizacja bazy nie powiedzie się.
        """
        repaired_by_symbol: dict[str, set[datetime]] = {}
        for candle in repaired_candles:
            candle_open = candle.datetime.astimezone(timezone.utc).replace(
                tzinfo=None
            )
            repaired_by_symbol.setdefault(candle.symbol, set()).add(candle_open)

        for symbol, repaired_times in repaired_by_symbol.items():
            if not repaired_times:
                continue
            first_repaired_time = min(repaired_times)
            last_repaired_time = max(repaired_times)
            cursor.execute(
                f"""
                SELECT t.id, s.product,
                       COALESCE(
                           t.calculation_start_utc, t.signal_close_utc
                       ),
                       t.ai_decision_status, t.open_price,
                       t.stop_loss_price, t.take_profit_price, t.true_spread,
                       t.transaction_status, t.closed_at_utc, s.price
                FROM `transactions` AS t
                JOIN signals AS s ON s.id = t.signal_id
                WHERE s.product = %s
                    AND s.candle_source = '{self._source.value}'
                    AND t.transaction_status IN (
                        'awaiting', 'in progress', 'closed'
                    )
                    AND COALESCE(
                        t.calculation_start_utc, t.signal_close_utc
                    ) <= %s
                    AND (
                        t.transaction_status != 'closed'
                        OR t.closed_at_utc > %s
                    )
                    AND (
                        t.calculation_start_utc IS NULL
                        OR EXISTS (
                            SELECT 1
                            FROM {self._source.table} AS start_candle
                            WHERE start_candle.symbol = s.product
                                AND DATE_SUB(
                                    start_candle.datetime,
                                    INTERVAL
                                        start_candle.utc_offset_minutes MINUTE
                                ) = t.calculation_start_utc
                        )
                    )
                ORDER BY t.id
                FOR UPDATE
                """,
                (symbol, last_repaired_time, first_repaired_time),
            )
            affected_transactions = []
            for transaction in cursor.fetchall():
                signal_close = _as_utc_naive(transaction[2])
                transaction_status = transaction[8]
                closed_at = (
                    _as_utc_naive(transaction[9])
                    if transaction[9] is not None
                    else None
                )
                if any(
                    signal_close <= repaired_time
                    and (
                        transaction_status != "closed"
                        or (closed_at is not None and repaired_time < closed_at)
                    )
                    for repaired_time in repaired_times
                ):
                    affected_transactions.append(transaction)

            if not affected_transactions:
                continue

            earliest_signal_close = min(
                _as_utc_naive(transaction[2])
                for transaction in affected_transactions
            )
            historical_candles = self._fetch_historical_candles(
                cursor, symbol, earliest_signal_close
            )
            for transaction in affected_transactions:
                (
                    transaction_id,
                    transaction_symbol,
                    signal_close_value,
                    direction,
                    open_price_value,
                    stop_loss_value,
                    take_profit_value,
                    spread_value,
                    previous_status,
                    _closed_at,
                    signal_price_value,
                ) = transaction
                signal_close = _as_utc_naive(signal_close_value)
                opened_immediately = (
                    Decimal(str(open_price_value))
                    == Decimal(str(signal_price_value))
                )
                initial_status = (
                    "in progress" if opened_immediately else "awaiting"
                )
                initial_time_to_open = 0 if opened_immediately else None
                initial_opened_at = signal_close if opened_immediately else None
                cursor.execute(
                    """
                    UPDATE `transactions`
                    SET transaction_status = %s,
                        time_to_open = %s,
                        time_from_open_to_close = NULL,
                        transaction_saldo = NULL,
                        transaction_100zl_deal = NULL,
                        opened_at_utc = %s,
                        closed_at_utc = NULL
                    WHERE id = %s AND transaction_status = %s
                    """,
                    (
                        initial_status,
                        initial_time_to_open,
                        initial_opened_at,
                        transaction_id,
                        previous_status,
                    ),
                )
                self._process_transaction(
                    cursor,
                    (
                        transaction_id,
                        transaction_symbol,
                        signal_close_value,
                        direction,
                        open_price_value,
                        stop_loss_value,
                        take_profit_value,
                        spread_value,
                        initial_status,
                        initial_opened_at,
                        signal_price_value,
                    ),
                    historical_candles,
                )

    def _process_open_transactions(
        self, cursor: Any, symbols: Sequence[str]
    ) -> None:
        """Przetwarza otwarte transakcje podanych instrumentów.

        Args:
            cursor: Kursor MySQL bieżącej operacji.
            symbols: Instrumenty do sprawdzenia.

        Raises:
            ValueError: Gdy parametry transakcji są błędne.
            mysql.connector.Error: Gdy operacja na bazie się nie powiedzie.
        """
        if not symbols:
            return
        placeholders = ", ".join(["%s"] * len(symbols))
        cursor.execute(
            f"""
            SELECT t.id, s.product,
                   COALESCE(
                       t.calculation_start_utc, t.signal_close_utc
                   ),
                   t.ai_decision_status,
                   t.open_price, t.stop_loss_price, t.take_profit_price,
                   t.true_spread, t.transaction_status, t.opened_at_utc,
                   s.price
            FROM `transactions` AS t
            JOIN signals AS s ON s.id = t.signal_id
            WHERE s.product IN ({placeholders})
                AND s.candle_source = '{self._source.value}'
                AND t.transaction_status IN ('awaiting', 'in progress')
                AND (
                    t.calculation_start_utc IS NULL
                    OR EXISTS (
                        SELECT 1
                        FROM {self._source.table} AS start_candle
                        WHERE start_candle.symbol = s.product
                            AND DATE_SUB(
                                start_candle.datetime,
                                INTERVAL start_candle.utc_offset_minutes MINUTE
                            ) = t.calculation_start_utc
                    )
                )
            ORDER BY t.id
            """,
            tuple(symbols),
        )
        for transaction in cursor.fetchall():
            self._process_transaction(
                cursor,
                transaction,
                self._select_candles(cursor, transaction),
            )

    def _select_candles(
        self, cursor: Any, transaction: tuple[Any, ...]
    ) -> list[TransactionCandle]:
        """Pobiera z bazy świecę wejścia i wyjścia dla jednej transakcji.

        Args:
            cursor: Kursor MySQL bieżącej operacji.
            transaction: Wiersz otwartej transakcji.

        Returns:
            Świece w kolejności czasu (może być pusta lista).

        Raises:
            ValueError: Gdy kierunek transakcji jest nieznany.
            mysql.connector.Error: Gdy odczyt z bazy się nie powiedzie.
        """
        (
            _transaction_id, symbol, signal_close_utc, direction, open_price,
            stop_loss, take_profit, _spread, status, opened_at_utc,
            signal_price,
        ) = transaction
        return self._candle_selector.select(
            cursor,
            symbol=symbol,
            start_utc=_as_utc_naive(signal_close_utc),
            status=status,
            opened_at_utc=(
                _as_utc_naive(opened_at_utc)
                if opened_at_utc is not None
                else None
            ),
            direction=direction,
            open_price=Decimal(str(open_price)),
            signal_price=Decimal(str(signal_price)),
            stop_loss=Decimal(str(stop_loss)),
            take_profit=Decimal(str(take_profit)),
        )

    def _process_transaction(
        self,
        cursor: Any,
        transaction: tuple[Any, ...],
        candles: Sequence[TransactionCandle],
    ) -> None:
        """Przetwarza transakcję od pierwszej świecy po zapisanym punkcie startu."""
        (
            transaction_id,
            symbol,
            signal_close_utc,
            direction,
            open_price_value,
            stop_loss_value,
            take_profit_value,
            spread_value,
            transaction_status,
            opened_at_utc,
            signal_price_value,
        ) = transaction
        signal_close = _as_utc_naive(signal_close_utc)
        open_price = Decimal(str(open_price_value))
        signal_price = Decimal(str(signal_price_value))
        stop_loss = Decimal(str(stop_loss_value))
        take_profit = Decimal(str(take_profit_value))
        spread = Decimal(str(spread_value))
        opened_at = (
            _as_utc_naive(opened_at_utc) if opened_at_utc is not None else None
        )
        status = transaction_status

        for candle in candles:
            candle_open = _as_utc_naive(candle.datetime)
            if candle_open < signal_close:
                continue
            candle_close = candle_open + timedelta(minutes=1)
            opened_on_current_candle = False

            if status == "awaiting":
                if open_price == signal_price:
                    cursor.execute(
                        """
                        UPDATE `transactions`
                        SET transaction_status = 'in progress',
                            time_to_open = 0,
                            opened_at_utc = %s
                        WHERE id = %s AND transaction_status = 'awaiting'
                        """,
                        (signal_close, transaction_id),
                    )
                    status = "in progress"
                    opened_at = signal_close
                else:
                    if not _entry_level_reached(
                        direction, candle, open_price, signal_price
                    ):
                        continue
                    time_to_open = self._count_open_delay_minutes(
                        cursor,
                        symbol,
                        signal_close,
                        candle_open,
                    )
                    cursor.execute(
                        """
                        UPDATE `transactions`
                        SET transaction_status = 'in progress',
                            time_to_open = %s,
                            opened_at_utc = %s
                        WHERE id = %s AND transaction_status = 'awaiting'
                        """,
                        (time_to_open, candle_close, transaction_id),
                    )
                    status = "in progress"
                    opened_at = candle_close
                    opened_on_current_candle = True

            if status != "in progress":
                continue
            if opened_at is None:
                raise ValueError(
                    f"Transakcja {transaction_id} nie ma czasu otwarcia."
                )
            if not opened_on_current_candle and candle_open < opened_at:
                continue

            stop_hit, take_profit_hit = _exit_levels_touched(
                direction, candle, stop_loss, take_profit
            )
            if not stop_hit and not take_profit_hit:
                continue

            exit_price = stop_loss if stop_hit else take_profit
            saldo = _calculate_balance(
                direction, open_price, exit_price, spread
            )
            deal_value = calculate_deal_value(saldo, open_price)
            elapsed_candles = (
                0
                if opened_on_current_candle
                else self._count_transaction_candles(
                    cursor,
                    symbol,
                    opened_at,
                    candle_open,
                )
            )
            cursor.execute(
                """
                UPDATE `transactions`
                SET transaction_status = 'closed',
                    time_from_open_to_close = %s,
                    transaction_saldo = %s,
                    transaction_100zl_deal = %s,
                    closed_at_utc = %s
                WHERE id = %s AND transaction_status = 'in progress'
                """,
                (
                    elapsed_candles,
                    saldo,
                    deal_value,
                    candle_close,
                    transaction_id,
                ),
            )
            break

    def _count_open_delay_minutes(
        self,
        cursor: Any,
        symbol: str,
        signal_close_utc: datetime,
        entry_candle_open_utc: datetime,
    ) -> int:
        """Zwraca numer świecy M1, która osiągnęła cenę wejścia."""
        cursor.execute(
            f"""
            SELECT COUNT(*)
            FROM {self._source.table}
            WHERE symbol = %s
                AND DATE_SUB(datetime, INTERVAL utc_offset_minutes MINUTE)
                    >= %s
                AND DATE_SUB(datetime, INTERVAL utc_offset_minutes MINUTE)
                    <= %s
            """,
            (symbol, signal_close_utc, entry_candle_open_utc),
        )
        row = cursor.fetchone()
        if row is None or row[0] < 1:
            raise ValueError(
                "Nie znaleziono świecy wejścia w zapisanej historii M1."
            )
        return int(row[0])

    def _count_transaction_candles(
        self,
        cursor: Any,
        symbol: str,
        opened_at_utc: datetime,
        exit_candle_open_utc: datetime,
    ) -> int:
        """Liczy świece od otwarcia do świecy wyjścia, niezależnie od przerw."""
        cursor.execute(
            f"""
            SELECT COUNT(*)
            FROM {self._source.table}
            WHERE symbol = %s
                AND DATE_SUB(datetime, INTERVAL utc_offset_minutes MINUTE)
                    >= %s
                AND DATE_SUB(datetime, INTERVAL utc_offset_minutes MINUTE)
                    <= %s
            """,
            (symbol, opened_at_utc, exit_candle_open_utc),
        )
        row = cursor.fetchone()
        if row is None or row[0] < 1:
            raise ValueError(
                "Nie znaleziono świec M1 potrzebnych do obliczenia czasu transakcji."
            )
        return int(row[0])


def _as_utc_naive(value: datetime) -> datetime:
    """Normalizuje czas UTC do postaci naiwnej używanej przez kolumnę DATETIME."""
    if value.tzinfo is None or value.utcoffset() is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def _exit_levels_touched(
    direction: str,
    candle: TransactionCandle,
    stop_loss: Decimal,
    take_profit: Decimal,
) -> tuple[bool, bool]:
    """Sprawdza SL i TP, zwracając oba trafienia do konserwatywnego rozstrzygnięcia."""
    return exit_levels_touched(
        direction, candle.high, candle.low, stop_loss, take_profit
    )


def _entry_level_reached(
    direction: str,
    candle: TransactionCandle,
    entry_price: Decimal,
    signal_price: Decimal,
) -> bool:
    """Sprawdza ruch ceny do ENTRY względem zamknięcia świecy sygnałowej."""
    if direction not in ("long", "short"):
        raise ValueError("Kierunek transakcji musi mieć wartość long albo short.")
    if entry_price > signal_price:
        return candle.high >= entry_price
    if entry_price < signal_price:
        return candle.low <= entry_price
    return False


def _calculate_balance(
    direction: str,
    open_price: Decimal,
    exit_price: Decimal,
    spread: Decimal,
) -> Decimal:
    """Liczy wynik po odjęciu spreadu (reguły wspólne z wariantami TP/SL)."""
    return calculate_balance(direction, open_price, exit_price, spread)
