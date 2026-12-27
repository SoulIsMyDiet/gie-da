"""Testy bezpiecznego wyboru spreadu dla migracji historycznej."""

from __future__ import annotations

import sys
import unittest
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from signal_spread_migration import (  # noqa: E402
    MigrationDecision,
    SignalSpreadData,
    classify_signal,
)


class SignalSpreadMigrationTests(unittest.TestCase):
    """Sprawdza, że migracja wybiera spread tylko przy jednoznacznych danych."""

    def make_data(
        self,
        *,
        fixed_spread: Decimal | None = Decimal("0.01000"),
        transaction_count: int = 2,
        transactions_with_spread: int = 2,
        distinct_transaction_spreads: int = 1,
        minimum_transaction_spread: Decimal | None = Decimal("0.00159"),
        maximum_transaction_spread: Decimal | None = Decimal("0.00159"),
        potential_signal_id: int | None = 5231,
    ) -> SignalSpreadData:
        """Buduje rekord testowy bez połączenia z bazą danych."""
        return SignalSpreadData(
            signal_id=5231,
            product="USD/MXN",
            potential_id=1569,
            potential_signal_id=potential_signal_id,
            fixed_spread=fixed_spread,
            potential_calculated=True,
            transaction_count=transaction_count,
            transactions_with_spread=transactions_with_spread,
            distinct_transaction_spreads=distinct_transaction_spreads,
            minimum_transaction_spread=minimum_transaction_spread,
            maximum_transaction_spread=maximum_transaction_spread,
            transaction_ids=(701, 702),
            metrics={},
        )

    def test_multiple_transactions_with_same_spread_are_unambiguous(self) -> None:
        """Używa wspólnej wartości, gdy wszystkie transakcje są zgodne."""
        decision = classify_signal(self.make_data())

        self.assertIsInstance(decision, MigrationDecision)
        self.assertEqual(decision.replacement_spread, Decimal("0.00159"))
        self.assertTrue(decision.should_update)

    def test_multiple_different_spreads_are_skipped(self) -> None:
        """Nie wybiera arbitralnie jednego spreada z różnych transakcji."""
        decision = classify_signal(
            self.make_data(
                distinct_transaction_spreads=2,
                maximum_transaction_spread=Decimal("0.00160"),
            )
        )

        self.assertIsNone(decision.replacement_spread)
        self.assertFalse(decision.should_update)
        self.assertIn("niejednoznaczny", decision.status)

    def test_missing_transaction_is_skipped(self) -> None:
        """Nie zgaduje spreada, jeśli sygnał nie ma transakcji."""
        decision = classify_signal(
            self.make_data(
                transaction_count=0,
                transactions_with_spread=0,
                distinct_transaction_spreads=0,
                minimum_transaction_spread=None,
                maximum_transaction_spread=None,
            )
        )

        self.assertIsNone(decision.replacement_spread)
        self.assertFalse(decision.should_update)
        self.assertIn("brak transakcji", decision.status)

    def test_already_matching_spread_is_idempotent(self) -> None:
        """Nie planuje aktualizacji, gdy wartość w potencjale już jest zgodna."""
        decision = classify_signal(
            self.make_data(fixed_spread=Decimal("0.00159"))
        )

        self.assertEqual(decision.status, "JUŻ ZGODNY")
        self.assertFalse(decision.should_update)
