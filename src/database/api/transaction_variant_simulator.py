"""Symulacja wyniku wariantu TP/SL na podstawie tych samych świec co oryginał."""

# Backend
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Iterable, Sequence

from transaction_simulation_rules import (
    calculate_balance,
    calculate_deal_value,
    decide_exit,
    to_decimal,
)
from transaction_variant_definitions import VariantDefinition
from transaction_variant_levels import calculate_variant_levels

# Statusy kończące symulację; reszta może się zmienić po nowych świecach.
STATUS_AWAITING = "awaiting"
STATUS_IN_PROGRESS = "in progress"
STATUS_CLOSED = "closed"
STATUS_CANCELED = "canceled"
STATUS_NO_DATA = "no_data"
STATUS_ERROR = "error"

# Przyczyny braku danych, które mogą zniknąć po uzupełnieniu historii świec.
RETRIABLE_REASONS = frozenset({"candle_gap", "no_candles"})


@dataclass(frozen=True)
class SourceTransaction:
    """Dane oryginalnej transakcji potrzebne do symulacji wariantu.

    Wszystkie czasy są w UTC bez strefy (jak kolumny DATETIME w bazie).
    """

    transaction_id: int
    product: str
    direction: str
    open_price: Any
    take_profit_price: Any
    stop_loss_price: Any
    true_spread: Any
    signal_price: Any
    status: str
    signal_close_utc: datetime
    opened_at_utc: datetime | None


@dataclass(frozen=True)
class MarketCandle:
    """Minimalne dane świecy M1: czas otwarcia (UTC) oraz High/Low."""

    open_utc: datetime
    high: Decimal
    low: Decimal


@dataclass(frozen=True)
class VariantResult:
    """Wynik symulacji jednego wariantu, gotowy do zapisu w bazie."""

    simulation_status: str
    status_reason: str | None
    take_profit_price: Decimal | None
    stop_loss_price: Decimal | None
    exit_reason: str | None = None
    same_candle_conflict: bool = False
    time_from_open_to_close: int | None = None
    transaction_saldo: Decimal | None = None
    transaction_100zl_deal: Decimal | None = None
    closed_at_utc: datetime | None = None

    @property
    def is_final(self) -> bool:
        """Czy wynik jest ostateczny (nie wymaga ponownej symulacji)."""
        if self.simulation_status in (STATUS_CLOSED, STATUS_CANCELED):
            return True
        if self.simulation_status == STATUS_NO_DATA:
            return self.status_reason not in RETRIABLE_REASONS
        return False


def as_utc_naive(value: datetime) -> datetime:
    """Normalizuje czas do UTC bez strefy (jak kolumna DATETIME)."""
    if value.tzinfo is None or value.utcoffset() is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def scan_start_utc(source: SourceTransaction) -> datetime:
    """Zwraca pierwszą świecę, którą trzeba sprawdzić pod kątem TP/SL.

    Przy wejściu natychmiastowym skan zaczyna się od momentu otwarcia, a przy
    wejściu po osiągnięciu ceny — od świecy wejścia (też może trafić w TP/SL),
    czyli minutę przed zapisanym czasem otwarcia. Tak samo robi oryginał.
    """
    if source.opened_at_utc is None:
        return as_utc_naive(source.signal_close_utc)
    opened_at = as_utc_naive(source.opened_at_utc)
    if _opened_immediately(source):
        return opened_at
    return opened_at - timedelta(minutes=1)


def _opened_immediately(source: SourceTransaction) -> bool:
    """Czy pozycja otwarła się od razu (cena wejścia równa cenie sygnału)."""
    return to_decimal(source.open_price) == to_decimal(source.signal_price)


def simulate_variant(
    source: SourceTransaction,
    variant: VariantDefinition,
    candles: Iterable[MarketCandle],
    missing_candle_times: Iterable[datetime] = (),
) -> VariantResult:
    """Symuluje wariant przy użyciu reguł wspólnych z oryginalną transakcją.

    Args:
        source: Oryginalna transakcja (cena wejścia, spread, czas otwarcia).
        variant: Definicja wariantu (zmiany odległości TP/SL).
        candles: Świece M1 instrumentu (UTC); kolejność dowolna.
        missing_candle_times: Czasy świec oznaczonych jako brakujące (luki).

    Returns:
        VariantResult. Gdy wyniku nie da się wiarygodnie policzyć, status to
        no_data z przyczyną; nigdy nie podstawiamy sztucznej wartości.

    Raises:
        ValueError: Gdy kierunek lub dane liczbowe są nie do odczytania.
    """
    levels = calculate_variant_levels(
        source.direction,
        source.product,
        source.open_price,
        source.take_profit_price,
        source.stop_loss_price,
        variant,
    )
    if levels.reason is not None:
        return VariantResult(STATUS_NO_DATA, levels.reason, None, None)
    take_profit = levels.take_profit_price
    stop_loss = levels.stop_loss_price
    assert take_profit is not None and stop_loss is not None

    def result(status: str, reason: str | None = None, **extra: Any) -> VariantResult:
        return VariantResult(status, reason, take_profit, stop_loss, **extra)

    # Wariant nie zmienia wejścia, więc cykl życia przed otwarciem jest taki sam.
    if source.status == STATUS_CANCELED:
        return result(STATUS_CANCELED)
    if source.status == STATUS_AWAITING:
        return result(STATUS_AWAITING)
    if source.status not in ("in progress", "closed"):
        return result(STATUS_NO_DATA, "unsupported_source_status")
    if source.opened_at_utc is None:
        return result(STATUS_NO_DATA, "missing_open_time")

    opened_at = as_utc_naive(source.opened_at_utc)
    scan_start = scan_start_utc(source)
    open_price = to_decimal(source.open_price)
    spread = to_decimal(source.true_spread)
    ordered = sorted(
        (
            candle
            for candle in candles
            if as_utc_naive(candle.open_utc) >= scan_start
        ),
        key=lambda candle: candle.open_utc,
    )
    gap_times = {as_utc_naive(moment) for moment in missing_candle_times}
    immediate = _opened_immediately(source)
    entry_candle_open = None if immediate else scan_start

    for candle in ordered:
        candle_open = as_utc_naive(candle.open_utc)
        decision = decide_exit(
            source.direction, candle.high, candle.low, stop_loss, take_profit
        )
        if decision.reason is None or decision.exit_price is None:
            continue
        # Brakująca świeca przed wyjściem mogła zmienić wynik — nie zgadujemy.
        if any(scan_start <= gap <= candle_open for gap in gap_times):
            return result(STATUS_NO_DATA, "candle_gap")
        saldo = calculate_balance(
            source.direction, open_price, decision.exit_price, spread
        )
        elapsed = (
            0
            if entry_candle_open is not None and candle_open == entry_candle_open
            else sum(
                1
                for earlier in ordered
                if opened_at <= as_utc_naive(earlier.open_utc) <= candle_open
            )
        )
        return result(
            STATUS_CLOSED,
            None,
            exit_reason=decision.reason,
            same_candle_conflict=decision.same_candle_conflict,
            time_from_open_to_close=elapsed,
            transaction_saldo=saldo,
            transaction_100zl_deal=calculate_deal_value(saldo, open_price),
            closed_at_utc=candle_open + timedelta(minutes=1),
        )

    if not ordered and source.status == "closed":
        # Oryginał się zamknął, a brak świec do powtórzenia symulacji.
        return result(STATUS_NO_DATA, "no_candles")
    return result(STATUS_IN_PROGRESS)
