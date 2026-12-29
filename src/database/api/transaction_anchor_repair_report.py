"""Zestawienie wyników naprawy czasu wejścia transakcji (przed i po)."""

# Backend
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal


@dataclass(frozen=True)
class TransactionState:
    """Stan jednej transakcji w wybranym momencie.

    Attributes:
        status: Status transakcji, np. ``closed``.
        saldo: Wynik cenowy albo ``None``, gdy transakcja nie jest zamknięta.
    """

    status: str
    saldo: Decimal | None


@dataclass
class RepairReport:
    """Liczby opisujące, co zmieniła naprawa."""

    affected_transactions: int = 0
    recalculated_potentials: int = 0
    statuses_before: Counter = field(default_factory=Counter)
    statuses_after: Counter = field(default_factory=Counter)
    loss_to_profit: int = 0
    profit_to_loss: int = 0
    no_longer_closed: int = 0
    saldo_before: dict[str, Decimal] = field(default_factory=dict)
    saldo_after: dict[str, Decimal] = field(default_factory=dict)


def build_report(
    before: dict[int, tuple[str, TransactionState]],
    after: dict[int, tuple[str, TransactionState]],
) -> RepairReport:
    """Porównuje stany transakcji sprzed naprawy i po niej.

    Args:
        before: ``{id: (instrument, stan)}`` przed naprawą.
        after: Ten sam układ po naprawie.

    Returns:
        Raport z licznikami statusów, zmian wyniku i sumami sald.
    """
    report = RepairReport(affected_transactions=len(before))
    for transaction_id, (product, old) in before.items():
        new = after[transaction_id][1]
        report.statuses_before[old.status] += 1
        report.statuses_after[new.status] += 1
        report.saldo_before[product] = (
            report.saldo_before.get(product, Decimal("0"))
            + (old.saldo or Decimal("0"))
        )
        report.saldo_after[product] = (
            report.saldo_after.get(product, Decimal("0"))
            + (new.saldo or Decimal("0"))
        )
        if old.saldo is not None and new.saldo is not None:
            if old.saldo < 0 < new.saldo:
                report.loss_to_profit += 1
            elif new.saldo < 0 < old.saldo:
                report.profit_to_loss += 1
        if old.status == "closed" and new.status != "closed":
            report.no_longer_closed += 1
    return report


# Front
def format_report(report: RepairReport, executed: bool) -> str:
    """Zamienia raport na czytelny tekst po polsku.

    Args:
        report: Liczby zebrane podczas naprawy.
        executed: Czy zmiany zostały zapisane w bazie.

    Returns:
        Tekst do wypisania w konsoli.
    """
    title = (
        "=== Naprawa ZAPISANA ==="
        if executed
        else "=== Próba (dry-run): nic nie zapisano ==="
    )
    lines = [
        title,
        f"Transakcje z błędnym czasem wejścia: {report.affected_transactions}",
        f"Sygnały z przeliczonym potencjałem:  {report.recalculated_potentials}",
        f"Statusy przed: {dict(sorted(report.statuses_before.items()))}",
        f"Statusy po:    {dict(sorted(report.statuses_after.items()))}",
        f"Strata -> zysk: {report.loss_to_profit}",
        f"Zysk -> strata: {report.profit_to_loss}",
        f"Były zamknięte, już nie są: {report.no_longer_closed}",
        "Suma sald wg instrumentu (przed -> po):",
    ]
    for product in sorted(report.saldo_before):
        lines.append(
            f"  - {product}: {report.saldo_before[product]} -> "
            f"{report.saldo_after[product]}"
        )
    return "\n".join(lines)
