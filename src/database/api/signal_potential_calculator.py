"""Oblicza i zapisuje wyniki hipotetycznych transakcji dla sygnałów."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_DOWN
from typing import Any, Sequence
from zoneinfo import ZoneInfo

from signal_candle_source import CandleSource
from transaction_start_time import (
    find_insert_minute_utc,
    market_candle_exists,
    resolve_signal_close_utc,
    uses_insert_time_anchor,
)

WARSAW_TIME_ZONE = ZoneInfo("Europe/Warsaw")
SINGLE_CANDLE_BALANCE_COLUMNS = tuple(
    f"saldo{candle_number}can" for candle_number in range(1, 61)
)
LEGACY_CANDLE_SOURCE_MAX_SIGNAL_ID = 5230
logger = logging.getLogger(__name__)


class SignalPotentialCalculator:
    """Wylicza salda sygnałów na podstawie kolejnych zamkniętych świec M1."""

    SPREAD_PRICE = Decimal("0.00030")
    SPREADS_BY_PRODUCT = {
        "EUR/USD": Decimal("0.00030"),
        "EUR/USD": Decimal("0.00030"),
        "USD/MXN": Decimal("0.01000"),
        "USD/JPY": Decimal("0.03000"),
        "XAU/USD": Decimal("0.30000"),
        "ES": Decimal("0.60000"),
        "GER30": Decimal("1.50000"),
    }
    DEPOSIT_PLN = Decimal("100")
    LEVERAGE = Decimal("30")
    BALANCE_DECIMAL_PLACES = Decimal("0.00001")

    @classmethod
    def spread_for_product(cls, product: str) -> Decimal:
        """Zwraca przyjęty spread dla instrumentu lub zgłasza brak konfiguracji.

        Args:
            product: Symbol instrumentu zapisany w kolumnie ``signals.product``.

        Returns:
            Szacowany spread wyrażony w jednostkach ceny instrumentu.

        Raises:
            ValueError: Gdy instrument nie ma skonfigurowanego spreadu.
        """
        try:
            return cls.SPREADS_BY_PRODUCT[product]
        except KeyError as error:
            raise ValueError(
                f"Brak domyślnego spreadu dla instrumentu {product!r}."
            ) from error

    def calculate(
        self,
        direction: str,
        entry_price: Decimal,
        candles: Sequence[tuple[Decimal, Decimal] | None],
        spread_price: Decimal | None = None,
    ) -> dict[str, Decimal | int | None]:
        """Liczy salda dla 60 kolejnych minut, pomijając brakujące świece.

        Args:
            direction: Kierunek sygnału: ``long`` albo ``short``.
            entry_price: Cena wejścia sygnału.
            candles: Świece w kolejności czasu jako pary ``(high, low)``;
                brakującą świecę reprezentuje ``None``.
            spread_price: Spread odejmowany od każdej zmiany ceny.

        Returns:
            Słownik obliczonych wartości; wyniki niekompletnych okien mają
            wartość ``None``.

        Raises:
            ValueError: Gdy kierunek, cena wejścia lub spread są nieprawidłowe.
        """
        normalized_direction = direction.lower()
        if normalized_direction not in ("long", "short"):
            raise ValueError("Kierunek sygnału musi mieć wartość long albo short.")
        if entry_price <= 0:
            raise ValueError("Cena wejścia musi być większa od zera.")
        effective_spread = (
            self.SPREAD_PRICE if spread_price is None else spread_price
        )
        if effective_spread < 0:
            raise ValueError("Spread nie może być ujemny.")

        results: dict[str, Decimal | int | None] = {
            column_name: None
            for column_name in SINGLE_CANDLE_BALANCE_COLUMNS
        }
        results.update({
            "saldo_10aggr_candles": None,
            "saldo_20_aggr_candles": None,
            "average_saldo_20_minutes": None,
            "best_candle_20_minute": None,
            "100zl_deal_20": None,
            "best_candle_60_minute": None,
            "saldo_60_aggr_candles": None,
            "average_saldo_60_minutes": None,
            "100zl_deal_60": None,
        })

        for index, candle in enumerate(candles[:60]):
            if candle is None:
                continue
            high, low = candle
            results[SINGLE_CANDLE_BALANCE_COLUMNS[index]] = self._balance(
                normalized_direction, entry_price, high, low, effective_spread
            )

        first_10_candles = [
            candle for candle in candles[:10] if candle is not None
        ]
        if len(candles) >= 10 and first_10_candles:
            results["saldo_10aggr_candles"] = self._aggregate_balance(
                normalized_direction,
                entry_price,
                first_10_candles,
                effective_spread,
            )

        if len(candles) >= 20:
            balances_20 = [
                results[SINGLE_CANDLE_BALANCE_COLUMNS[index]]
                for index in range(20)
                if results[SINGLE_CANDLE_BALANCE_COLUMNS[index]] is not None
            ]
            if balances_20:
                results["average_saldo_20_minutes"] = (
                    sum(balances_20, Decimal("0")) / len(balances_20)
                )

            first_20_candles = [
                (index, candle)
                for index, candle in enumerate(candles[:20])
                if candle is not None
            ]
            if first_20_candles:
                selected_position = self._best_candle_index(
                    normalized_direction,
                    [candle for _, candle in first_20_candles],
                )
                selected_index, selected_candle = first_20_candles[
                    selected_position
                ]
                balance_20 = self._balance(
                    normalized_direction,
                    entry_price,
                    *selected_candle,
                    effective_spread,
                )
                results["saldo_20_aggr_candles"] = balance_20
                results["best_candle_20_minute"] = selected_index + 1
                results["100zl_deal_20"] = (
                    self.DEPOSIT_PLN * self.LEVERAGE * balance_20 / entry_price
                )

        # Backend
        if len(candles) >= 60:
            balances_60 = [
                results[SINGLE_CANDLE_BALANCE_COLUMNS[index]]
                for index in range(60)
                if results[SINGLE_CANDLE_BALANCE_COLUMNS[index]] is not None
            ]
            if balances_60:
                results["average_saldo_60_minutes"] = (
                    sum(balances_60, Decimal("0")) / len(balances_60)
                )

            first_60_candles = [
                (index, candle)
                for index, candle in enumerate(candles[:60])
                if candle is not None
            ]
            if first_60_candles:
                selected_position = self._best_candle_index(
                    normalized_direction,
                    [candle for _, candle in first_60_candles],
                )
                selected_index, selected_candle = first_60_candles[
                    selected_position
                ]
                balance_60 = self._balance(
                    normalized_direction,
                    entry_price,
                    *selected_candle,
                    effective_spread,
                )
                results["saldo_60_aggr_candles"] = balance_60
                results["best_candle_60_minute"] = selected_index + 1
                results["100zl_deal_60"] = (
                    self.DEPOSIT_PLN * self.LEVERAGE * balance_60 / entry_price
                )

        for field_name, value in results.items():
            if isinstance(value, Decimal):
                results[field_name] = value.quantize(
                    self.BALANCE_DECIMAL_PLACES, rounding=ROUND_DOWN
                )

        return results

    def update_pending(
        self,
        cursor: Any,
        product_symbols: set[str] | None = None,
        signal_ids: Sequence[int] | None = None,
        source: CandleSource = CandleSource.IBKR,
    ) -> None:
        """Zapisuje wyniki raz, gdy upłynie pierwsze 60-minutowe okno sygnału.

        Gotowość okna rozpoznaje po zapisaniu świecy o czasie równym lub
        późniejszym niż oczekiwany początek 60. świecy. Brakujące minuty
        pozostają puste i nie biorą udziału w obliczeniach. Sygnały do ID 5230
        korzystają z tabeli ``candles``, a nowsze ze świec brokera zapisanego
        przy sygnale (parametr ``source``): IBKR albo cTrader.
        Dla nowych sygnałów GER30 i ES okno zaczyna się w minucie
        ``insert_date`` świecy źródłowej i czeka na dokładnie pasującą świecę M1.
        Niepoprawny czas w parametrach sygnału zastępuje czasem zapisanym
        w kolumnie ``signals.datetime``, aby pojedynczy stary rekord nie
        blokował startu API. Parametr ``signal_ids`` ogranicza przeliczenie
        do wskazanych sygnałów, na przykład podczas migracji historycznej.
        """
        product_filter = ""
        parameters: list[Any] = []
        signal_filter = ""
        if signal_ids is not None:
            target_signal_ids = tuple(sorted(set(signal_ids)))
            if not target_signal_ids:
                return
            placeholders = ", ".join(["%s"] * len(target_signal_ids))
            signal_filter = f"AND p.signal_id IN ({placeholders})"
            parameters.extend(target_signal_ids)
        if product_symbols is not None:
            if not product_symbols:
                return
            placeholders = ", ".join(["%s"] * len(product_symbols))
            product_filter = f"AND s.product IN ({placeholders})"
            parameters.extend(sorted(product_symbols))

        cursor.execute(
            f"""
            SELECT p.signal_id, s.product, s.price, s.`signal`,
                   p.average_spread,
                   s.signal_parameters, s.datetime, s.source_timestamp
            FROM signal_potention AS p
            JOIN signals AS s ON s.id = p.signal_id
            WHERE p.potential_calculated = FALSE
                AND s.`signal` IN ('long', 'short')
                AND s.candle_source = '{source.value}'
                {signal_filter}
                {product_filter}
            ORDER BY p.signal_id
            """,
            tuple(parameters),
        )
        pending_signals = cursor.fetchall()

        for (
            signal_id,
            product,
            entry_price,
            direction,
            spread_price,
            signal_parameters,
            stored_signal_datetime,
            source_timestamp,
        ) in pending_signals:
            # Okno zaczyna się po zamknięciu świecy sygnałowej, inaczej
            # liczyłoby ceny sprzed chwili, w której dało się wejść.
            signal_close = resolve_signal_close_utc(source_timestamp)
            if signal_close is not None:
                signal_timestamp = signal_close.replace(tzinfo=None)
            else:
                try:
                    signal_timestamp = self._signal_timestamp(
                        signal_parameters
                    )
                except (TypeError, ValueError) as error:
                    if not isinstance(stored_signal_datetime, datetime):
                        raise ValueError(
                            f"Sygnał {signal_id} ma nieprawidłowy czas "
                            "w parametrach i w kolumnie datetime."
                        ) from error
                    logger.warning(
                        "Sygnał %s ma nieprawidłowy czas w "
                        "signal_parameters; używam signals.datetime jako "
                        "źródła zapasowego.",
                        signal_id,
                    )
                    if stored_signal_datetime.tzinfo is None:
                        stored_signal_datetime = (
                            stored_signal_datetime.replace(
                                tzinfo=WARSAW_TIME_ZONE
                            )
                        )
                    signal_timestamp = (
                        stored_signal_datetime.astimezone(timezone.utc)
                        .replace(tzinfo=None)
                    )
            if uses_insert_time_anchor(signal_id, product):
                insert_minute = find_insert_minute_utc(
                    cursor, product, source_timestamp, source
                )
                if insert_minute is None or not market_candle_exists(
                    cursor, product, insert_minute, source
                ):
                    continue
                signal_timestamp = insert_minute
            local_timestamp = signal_timestamp.replace(
                tzinfo=timezone.utc
            ).astimezone(WARSAW_TIME_ZONE)
            window_end = signal_timestamp + timedelta(minutes=60)
            maturity_timestamp = signal_timestamp + timedelta(minutes=59)
            maturity_local = maturity_timestamp.replace(
                tzinfo=timezone.utc
            ).astimezone(WARSAW_TIME_ZONE).replace(tzinfo=None)
            candle_table = (
                "candles"
                if signal_id <= LEGACY_CANDLE_SOURCE_MAX_SIGNAL_ID
                else source.table
            )
            cursor.execute(
                f"""
                SELECT 1
                FROM {candle_table}
                WHERE symbol = %s
                    AND datetime >= %s
                    AND DATE_SUB(
                        datetime, INTERVAL utc_offset_minutes MINUTE
                    ) >= %s
                LIMIT 1
                """,
                (
                    product,
                    maturity_local - timedelta(hours=1),
                    maturity_timestamp,
                ),
            )
            if cursor.fetchone() is None:
                continue

            search_from_local = (
                local_timestamp.replace(tzinfo=None) - timedelta(hours=1)
            )
            cursor.execute(
                f"""
                SELECT DATE_SUB(
                           datetime, INTERVAL utc_offset_minutes MINUTE
                       ),
                       high, low
                FROM {candle_table}
                WHERE symbol = %s
                    AND datetime >= %s
                    AND DATE_SUB(datetime, INTERVAL utc_offset_minutes MINUTE) >= %s
                    AND DATE_SUB(datetime, INTERVAL utc_offset_minutes MINUTE) < %s
                ORDER BY DATE_SUB(datetime, INTERVAL utc_offset_minutes MINUTE)
                """,
                (
                    product,
                    search_from_local,
                    signal_timestamp,
                    window_end,
                ),
            )
            candle_rows = cursor.fetchall()
            candles: list[tuple[Decimal, Decimal] | None] = [None] * 60
            for candle_timestamp, high, low in candle_rows:
                candle_index = int(
                    (candle_timestamp - signal_timestamp).total_seconds()
                    // 60
                )
                if 0 <= candle_index < 60 and candles[candle_index] is None:
                    candles[candle_index] = (
                        Decimal(str(high)),
                        Decimal(str(low)),
                    )
            balances = self.calculate(
                direction,
                Decimal(str(entry_price)),
                candles,
                Decimal(str(spread_price)),
            )
            persisted_result_columns = (
                *SINGLE_CANDLE_BALANCE_COLUMNS,
                "saldo_10aggr_candles",
                "saldo_20_aggr_candles",
                "best_candle_20_minute",
                "100zl_deal_20",
                "best_candle_60_minute",
                "saldo_60_aggr_candles",
                "100zl_deal_60",
                "average_saldo_20_minutes",
                "average_saldo_60_minutes",
            )
            update_assignments = ",\n".join(
                f"`{column_name}` = %s"
                for column_name in persisted_result_columns
            )
            cursor.execute(
                f"""
                UPDATE signal_potention
                SET potential_calculated = TRUE,
                    {update_assignments}
                WHERE signal_id = %s
                    AND potential_calculated = FALSE
                """,
                tuple(
                    balances[column_name]
                    for column_name in persisted_result_columns
                )
                + (signal_id,),
            )

    @classmethod
    def _balance(
        cls,
        direction: str,
        entry_price: Decimal,
        high: Decimal,
        low: Decimal,
        spread_price: Decimal,
    ) -> Decimal:
        """Zwraca zmianę kursu po odjęciu spreadu, bez obcinania strat."""
        if direction == "short":
            return entry_price - low - spread_price
        return high - entry_price - spread_price

    @classmethod
    def _aggregate_balance(
        cls,
        direction: str,
        entry_price: Decimal,
        candles: Sequence[tuple[Decimal, Decimal]],
        spread_price: Decimal,
    ) -> Decimal:
        """Liczy saldo z najlepszego ekstremum w podanym oknie świec."""
        selected_index = cls._best_candle_index(direction, candles)
        return cls._balance(
            direction, entry_price, *candles[selected_index], spread_price
        )

    @staticmethod
    def _best_candle_index(
        direction: str,
        candles: Sequence[tuple[Decimal, Decimal]],
    ) -> int:
        """Zwraca indeks najwyższego high LONG lub najniższego low SHORT."""
        if direction == "long":
            return max(range(len(candles)), key=lambda index: candles[index][0])
        return min(range(len(candles)), key=lambda index: candles[index][1])

    @staticmethod
    def _signal_timestamp(signal_parameters: Any) -> datetime:
        """Odczytuje czas świecy z JSON jako ISO 8601 lub sekundy Unix."""
        if isinstance(signal_parameters, str):
            payload = json.loads(signal_parameters)
        elif isinstance(signal_parameters, dict):
            payload = signal_parameters
        else:
            raise ValueError("Parametry sygnału mają nieobsługiwany format JSON.")

        timestamp = payload.get("timestamp")
        if isinstance(timestamp, int) and not isinstance(timestamp, bool):
            try:
                return datetime.fromtimestamp(
                    timestamp, timezone.utc
                ).replace(tzinfo=None)
            except (OverflowError, OSError, ValueError) as error:
                raise ValueError(
                    "Parametry sygnału nie zawierają prawidłowego czasu."
                ) from error
        if not isinstance(timestamp, str):
            raise ValueError("Parametry sygnału nie zawierają prawidłowego czasu.")
        try:
            parsed_timestamp = datetime.fromisoformat(
                timestamp.replace("Z", "+00:00")
            )
        except ValueError as error:
            raise ValueError(
                "Parametry sygnału nie zawierają prawidłowego czasu."
            ) from error
        if parsed_timestamp.tzinfo is None or parsed_timestamp.utcoffset() is None:
            raise ValueError("Czas sygnału musi zawierać strefę czasową.")
        return parsed_timestamp.astimezone(timezone.utc).replace(tzinfo=None)
