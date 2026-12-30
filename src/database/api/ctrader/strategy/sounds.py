"""Licznik sygnałów cTrader czekających na dźwięk w aplikacji."""

# Backend
from __future__ import annotations

import threading


class SignalSoundCounter:
    """Zlicza nowe sygnały; aplikacja C++ odbiera je i zeruje licznik."""

    def __init__(self) -> None:
        """Tworzy wyzerowany licznik."""
        self._lock = threading.Lock()
        self._count = 0

    def add(self, amount: int) -> None:
        """Dodaje nowe sygnały.

        Args:
            amount: Liczba sygnałów; wartości niedodatnie są pomijane.
        """
        if amount > 0:
            with self._lock:
                self._count += amount

    def take(self) -> int:
        """Zwraca liczbę sygnałów i zeruje licznik.

        Returns:
            Liczba sygnałów od poprzedniego odczytu.
        """
        with self._lock:
            count, self._count = self._count, 0
        return count
