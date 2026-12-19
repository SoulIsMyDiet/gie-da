"""Wspólne reguły rozstrzygania wyniku pozycji używane przez oryginał i warianty."""

# Backend
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_DOWN
from typing import Any

from signal_potential_calculator import SignalPotentialCalculator

BALANCE_QUANTUM = Decimal("0.0000000001")


def exit_levels_touched(
    direction: str,
    candle_high: Decimal,
    candle_low: Decimal,
    stop_loss: Decimal,
    take_profit: Decimal,
) -> tuple[bool, bool]:
    """Sprawdza, które poziomy dotknęła świeca.

    Args:
        direction: "long" albo "short".
        candle_high: Najwyższa cena świecy.
        candle_low: Najniższa cena świecy.
        stop_loss: Cena SL.
        take_profit: Cena TP.

    Returns:
        Para (SL dotknięty, TP dotknięty).

    Raises:
        ValueError: Gdy kierunek jest nieznany.
    """
    if direction == "long":
        return candle_low <= stop_loss, candle_high >= take_profit
    if direction == "short":
        return candle_high >= stop_loss, candle_low <= take_profit
    raise ValueError("Kierunek transakcji musi mieć wartość long albo short.")


@dataclass(frozen=True)
class ExitDecision:
    """Rozstrzygnięcie dla jednej świecy.

    Attributes:
        reason: "stop_loss", "take_profit" albo None, gdy nic nie dotknięto.
        exit_price: Cena wyjścia albo None.
        same_candle_conflict: True, gdy świeca objęła jednocześnie SL i TP.
    """

    reason: str | None
    exit_price: Decimal | None
    same_candle_conflict: bool


def decide_exit(
    direction: str,
    candle_high: Decimal,
    candle_low: Decimal,
    stop_loss: Decimal,
    take_profit: Decimal,
) -> ExitDecision:
    """Rozstrzyga wyjście z pozycji na jednej świecy.

    Bez danych tickowych nie znamy kolejności ruchu wewnątrz świecy M1,
    więc gdy świeca obejmuje oba poziomy, obowiązuje dotychczasowa,
    konserwatywna zasada: wygrywa SL.

    Returns:
        ExitDecision opisujący wynik świecy.
    """
    stop_hit, take_profit_hit = exit_levels_touched(
        direction, candle_high, candle_low, stop_loss, take_profit
    )
    if stop_hit:
        return ExitDecision("stop_loss", stop_loss, take_profit_hit)
    if take_profit_hit:
        return ExitDecision("take_profit", take_profit, False)
    return ExitDecision(None, None, False)


def calculate_balance(
    direction: str,
    open_price: Decimal,
    exit_price: Decimal,
    spread: Decimal,
) -> Decimal:
    """Liczy wynik pozycji po odjęciu spreadu (obcięty w dół do 10 miejsc).

    Raises:
        ValueError: Gdy kierunek jest nieznany.
    """
    if direction == "long":
        balance = exit_price - open_price - spread
    elif direction == "short":
        balance = open_price - exit_price - spread
    else:
        raise ValueError("Kierunek transakcji musi mieć wartość long albo short.")
    return balance.quantize(BALANCE_QUANTUM, rounding=ROUND_DOWN)


def calculate_deal_value(saldo: Decimal, open_price: Decimal) -> Decimal:
    """Przelicza saldo na wartość transakcji dla standardowego depozytu 100 zł.

    Args:
        saldo: Saldo pozycji w jednostkach ceny.
        open_price: Cena wejścia (dodatnia).

    Returns:
        Wartość transakcji obcięta w dół do ustalonej precyzji.
    """
    return (
        SignalPotentialCalculator.DEPOSIT_PLN
        * SignalPotentialCalculator.LEVERAGE
        * saldo
        / open_price
    ).quantize(
        SignalPotentialCalculator.BALANCE_DECIMAL_PLACES,
        rounding=ROUND_DOWN,
    )


def to_decimal(value: Any) -> Decimal:
    """Zamienia wartość z bazy na Decimal przez tekst (bez błędów float)."""
    return Decimal(str(value))
