"""Zestawienie transakcji rzeczywistych z symulowanymi (Backend).

Moduł jest czysty (bez bazy), więc można go w pełni testować. Zasady:
- brak danych to zawsze ``None`` (w TSV pusty tekst), nigdy zero;
- wartość pozycji (nominał) jest liczona osobno od wyniku finansowego (P/L);
- wynik symulacji jest przeliczany na tę samą ilość, którą faktycznie
  wykonano na rachunku, dzięki czemu porównanie jest uczciwe;
- transakcje otwarte nie wchodzą do sum wyników ani do różnic.
"""

from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Dict, Iterable, List, Mapping, Optional
from urllib.parse import quote

from real_trading.execution_math import (
    calculate_slippage,
    total_quantity,
    weighted_average_price,
)

STATUS_NOT_FILLED = "niewykonana"
STATUS_OPEN = "otwarta"
STATUS_CLOSED = "zamknięta"
RESULT_PROFIT = "zysk"
RESULT_LOSS = "strata"
RESULT_ZERO = "zero"

# Kolejność kolumn musi odpowiadać ComparisonCodec w C++.
ROW_COLUMNS = (
    "transaction_id", "signal_id", "signal_datetime", "algorithm", "product",
    "direction", "status", "partial", "sim_entry", "planned_entry",
    "filled_entry", "slippage_abs", "slippage_pct", "slippage_pips",
    "slippage_kind", "sim_take_profit", "sim_stop_loss", "real_take_profit",
    "real_stop_loss", "amount_pln", "quantity", "filled_quantity",
    "sim_notional", "real_notional", "sim_result", "real_result",
    "commission", "real_net_result", "difference", "order_status",
    "entry_limit", "limit_margin_abs", "limit_margin_pct",
)
TEXT_COLUMNS = frozenset((
    "algorithm", "product", "direction", "status", "slippage_kind",
    "order_status",
))
SUMMARY_COLUMNS = (
    "live_count", "matched_count", "unmatched_count", "open_count",
    "closed_count", "sim_sum", "real_sum", "sim_average", "real_average",
    "commission_sum", "slippage_average_pct", "slippage_cost_pln",
    "favorable_count", "unfavorable_count", "zero_count", "difference_sum",
    "shown_rows",
)

_PRICE_PLACES = 6


def _decimal(value: Any) -> Optional[Decimal]:
    """Zamienia wartość z bazy na Decimal; ``None`` zostaje ``None``.

    :param value: Liczba, tekst lub ``None``.
    :return: Wartość Decimal albo ``None``.
    """
    return None if value is None else Decimal(str(value))


def _to_pln(
    points: Optional[Decimal],
    quantity: Optional[Decimal],
    multiplier: Optional[Decimal],
    fx_rate: Optional[Decimal],
) -> Optional[Decimal]:
    """Przelicza różnicę cen na PLN: punkty × ilość × mnożnik × kurs.

    :return: Wartość w PLN lub ``None``, gdy brakuje któregokolwiek składnika.
    """
    if None in (points, quantity, multiplier, fx_rate):
        return None
    return points * quantity * multiplier * fx_rate


def _commission_pln(
    executions: List[Mapping[str, Any]],
    order_currency: str,
    fx_rate: Optional[Decimal],
) -> Optional[Decimal]:
    """Sumuje prowizje z wykonań i przelicza je na PLN.

    Zwraca ``None``, gdy dla któregokolwiek wykonania prowizja nie jest
    jeszcze znana albo waluty nie da się przeliczyć – częściowa suma
    zaniżałaby koszty.

    :param executions: Wszystkie wykonania zlecenia.
    :param order_currency: Waluta instrumentu.
    :param fx_rate: Kurs waluty instrumentu do PLN albo ``None``.
    :return: Prowizje w PLN lub ``None``.
    """
    if not executions:
        return None
    total = Decimal(0)
    for execution in executions:
        commission = _decimal(execution.get("commission"))
        if commission is None:
            return None
        currency = (execution.get("commission_currency") or "").upper()
        if currency == "PLN":
            total += commission
        elif currency == (order_currency or "").upper() and fx_rate:
            total += commission * fx_rate
        else:
            return None
    return total


def _result_kind(value: Optional[Decimal]) -> Optional[str]:
    """Klasyfikuje wynik jako zysk, stratę lub zero (``None`` bez danych)."""
    if value is None:
        return None
    if value > 0:
        return RESULT_PROFIT
    return RESULT_LOSS if value < 0 else RESULT_ZERO


def build_comparison_row(
    record: Mapping[str, Any], executions: List[Mapping[str, Any]]
) -> Dict[str, Any]:
    """Buduje jeden wiersz porównania dla zlecenia LIVE.

    :param record: Złączone dane zlecenia, propozycji i transakcji
        symulowanej (brak symulacji = klucze ``sim_*`` równe ``None``).
    :param executions: Wykonania tego zlecenia (``role``, ``quantity``,
        ``price``, ``commission``, ``commission_currency``).
    :return: Słownik wartości (``None`` = brak danych) oraz pola
        pomocnicze ``_result_kind`` i ``_slippage_cost_pln``.
    """
    direction = str(record.get("direction") or "").upper()
    sign = {"LONG": 1, "SHORT": -1}.get(direction)
    multiplier = _decimal(record.get("contract_multiplier"))
    fx_rate = _decimal(record.get("fx_rate_to_pln"))
    ordered_quantity = _decimal(record.get("quantity"))

    entries = [item for item in executions if item.get("role") == "entry"]
    exits = [item for item in executions if item.get("role") != "entry"]
    entry_quantity = total_quantity(entries)
    exit_quantity = total_quantity(exits)
    entry_average = weighted_average_price(entries)
    exit_average = weighted_average_price(exits)

    if entry_quantity == 0:
        status = STATUS_NOT_FILLED
    elif exit_quantity >= entry_quantity:
        status = STATUS_CLOSED
    else:
        status = STATUS_OPEN
    partial = bool(
        0 < entry_quantity < (ordered_quantity or entry_quantity)
    )

    planned = _decimal(record.get("planned_entry_price"))
    slippage = calculate_slippage(
        direction, planned, entry_average, str(record.get("product") or "")
    )

    closed_quantity = min(entry_quantity, exit_quantity)
    real_gross: Optional[Decimal] = None
    if status == STATUS_CLOSED and sign and entry_average and exit_average:
        real_gross = _to_pln(
            (exit_average - entry_average) * sign,
            closed_quantity, multiplier, fx_rate,
        )
    commission = _commission_pln(
        executions, str(record.get("currency") or ""), fx_rate
    )
    real_net = (
        real_gross - commission
        if real_gross is not None and commission is not None else None
    )

    sim_saldo = _decimal(record.get("sim_saldo"))
    sim_closed = record.get("sim_status") == "closed"
    sim_result: Optional[Decimal] = None
    if sim_closed and sim_saldo is not None and entry_quantity > 0:
        sim_result = _to_pln(sim_saldo, entry_quantity, multiplier, fx_rate)

    sim_open = _decimal(record.get("sim_open_price"))
    sim_notional = (
        _to_pln(sim_open, entry_quantity, multiplier, fx_rate)
        if entry_quantity > 0 else None
    )
    real_notional = (
        _to_pln(entry_average, entry_quantity, multiplier, fx_rate)
        if entry_quantity > 0 else None
    )
    difference = (
        real_net - sim_result
        if real_net is not None and sim_result is not None else None
    )
    slippage_cost = (
        _to_pln(slippage.absolute, entry_quantity, multiplier, fx_rate)
        if slippage else None
    )

    # Margines limitu: o ile limit wysłany do IBKR odbiega od ceny planowanej
    # (dopuszczalny poślizg), a nie rzeczywisty poślizg.
    entry_limit = _decimal(record.get("entry_limit_price"))
    limit_margin = (
        abs(entry_limit - planned)
        if entry_limit is not None and planned else None
    )
    limit_margin_pct = (
        limit_margin / planned * 100 if limit_margin is not None else None
    )

    return {
        "signal_id": record.get("signal_id"),
        "signal_datetime": record.get("signal_datetime"),
        "algorithm": record.get("algorithm_name"),
        "product": record.get("product"),
        "direction": direction or None,
        "status": status,
        "partial": partial,
        "sim_entry": sim_open,
        "planned_entry": planned,
        "filled_entry": entry_average,
        "slippage_abs": slippage.absolute if slippage else None,
        "slippage_pct": slippage.percent if slippage else None,
        "slippage_pips": slippage.pips if slippage else None,
        "slippage_kind": slippage.kind if slippage else None,
        "sim_take_profit": _decimal(record.get("sim_take_profit")),
        "sim_stop_loss": _decimal(record.get("sim_stop_loss")),
        "real_take_profit": _decimal(record.get("take_profit_price")),
        "real_stop_loss": _decimal(record.get("stop_loss_price")),
        "amount_pln": _decimal(record.get("amount_pln")),
        "quantity": ordered_quantity,
        "filled_quantity": entry_quantity if entry_quantity > 0 else None,
        "sim_notional": sim_notional,
        "real_notional": real_notional,
        "sim_result": sim_result,
        "real_result": real_gross,
        "commission": commission,
        "real_net_result": real_net,
        "difference": difference,
        "order_status": record.get("status"),
        "entry_limit": entry_limit,
        "limit_margin_abs": limit_margin,
        "limit_margin_pct": limit_margin_pct,
        "matched": record.get("sim_status") is not None,
        "_result_kind": _result_kind(real_net if real_net is not None
                                     else real_gross),
        "_slippage_cost_pln": slippage_cost,
    }


def _mean(values: List[Decimal]) -> Optional[Decimal]:
    """Średnia z listy lub ``None``, gdy lista jest pusta."""
    return sum(values, Decimal(0)) / len(values) if values else None


def build_summary(rows: Iterable[Mapping[str, Any]]) -> Dict[str, Any]:
    """Liczy podsumowanie dla wszystkich wierszy (po filtrach).

    Każda metryka uwzględnia tylko rekordy, dla których jest znana.
    Transakcje otwarte i niewykonane nie mają wyniku, więc nie wchodzą
    do sum ani średnich wyników.

    :param rows: Wiersze z :func:`build_comparison_row`.
    :return: Słownik zgodny z ``SUMMARY_COLUMNS`` (bez ``shown_rows``).
    """
    rows = list(rows)
    sim_results = [r["sim_result"] for r in rows if r["sim_result"] is not None]
    real_results = [
        r["real_net_result"] if r["real_net_result"] is not None
        else r["real_result"]
        for r in rows
        if r["real_net_result"] is not None or r["real_result"] is not None
    ]
    commissions = [r["commission"] for r in rows if r["commission"] is not None]
    slippage_pct = [
        r["slippage_pct"] for r in rows if r["slippage_pct"] is not None
    ]
    costs = [
        r["_slippage_cost_pln"] for r in rows
        if r["_slippage_cost_pln"] is not None
    ]
    differences = [r["difference"] for r in rows if r["difference"] is not None]

    def count_kind(kind: str) -> int:
        return sum(1 for r in rows if r["slippage_kind"] == kind)

    return {
        "live_count": len(rows),
        "matched_count": sum(1 for r in rows if r["matched"]),
        "unmatched_count": sum(1 for r in rows if not r["matched"]),
        "open_count": sum(1 for r in rows if r["status"] == STATUS_OPEN),
        "closed_count": sum(1 for r in rows if r["status"] == STATUS_CLOSED),
        "sim_sum": sum(sim_results, Decimal(0)) if sim_results else None,
        "real_sum": sum(real_results, Decimal(0)) if real_results else None,
        "sim_average": _mean(sim_results),
        "real_average": _mean(real_results),
        "commission_sum": sum(commissions, Decimal(0)) if commissions else None,
        "slippage_average_pct": _mean(slippage_pct),
        "slippage_cost_pln": sum(costs, Decimal(0)) if costs else None,
        "favorable_count": count_kind("korzystny"),
        "unfavorable_count": count_kind("niekorzystny"),
        "zero_count": count_kind("zerowy"),
        "difference_sum": sum(differences, Decimal(0)) if differences else None,
    }


def apply_computed_filters(
    rows: Iterable[Dict[str, Any]], filters: Mapping[str, Optional[str]]
) -> List[Dict[str, Any]]:
    """Filtruje wiersze po polach wyliczanych (status, wynik, poślizg).

    :param rows: Wszystkie wiersze (nie tylko widoczna strona).
    :param filters: Klucze ``status``, ``result``, ``slippage_kind``;
        wartość pusta oznacza brak filtra.
    :return: Wiersze spełniające wszystkie ustawione kryteria.
    """
    wanted = {
        "status": filters.get("status"),
        "_result_kind": filters.get("result"),
        "slippage_kind": filters.get("slippage_kind"),
    }
    return [
        row for row in rows
        if all(not value or row[key] == value for key, value in wanted.items())
    ]


def _format(value: Any, places: int) -> str:
    """Formatuje wartość do TSV; ``None`` to pusty tekst (brak danych)."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, Decimal):
        return f"{value:.{places}f}"
    return str(value)


def encode_row(row: Mapping[str, Any]) -> str:
    """Koduje wiersz porównania do TSV (teksty kodowane procentowo)."""
    fields = []
    for column in ROW_COLUMNS:
        value = row.get(column)
        places = 2 if column.endswith(("_pln", "_result", "notional",
                                       "difference", "commission")) else \
            (4 if column in ("slippage_pct", "slippage_pips",
                             "limit_margin_pct") else
             _PRICE_PLACES)
        text = _format(value, places)
        fields.append(quote(text, safe="") if column in TEXT_COLUMNS else text)
    return "\t".join(fields)


def encode_summary(summary: Mapping[str, Any], shown_rows: int) -> str:
    """Koduje podsumowanie do jednej linii TSV."""
    values = dict(summary, shown_rows=shown_rows)
    return "\t".join(_format(values.get(c), 2) for c in SUMMARY_COLUMNS)
