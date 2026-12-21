"""Wątek cyklicznie wyszukujący nowe propozycje rzeczywistych transakcji."""

# Backend
from __future__ import annotations

import logging
import threading

from real_trading.proposal_matcher import RealTradeProposalMatcher

logger = logging.getLogger(__name__)

# Odstęp między przeszukaniami nowych sygnałów (sekundy).
PROPOSAL_SCAN_INTERVAL_SECONDS = 3.0


class RealTradeProposalWorker:
    """Co kilka sekund wygasza stare i tworzy nowe propozycje."""

    def __init__(self, matcher: RealTradeProposalMatcher) -> None:
        """Przygotowuje wątek; ``start`` uruchamia go dopiero na żądanie."""
        self._matcher = matcher
        self._stop_event = threading.Event()
        self._thread = threading.Thread(
            target=self._run, name="real-trade-proposals", daemon=True
        )

    def start(self) -> None:
        """Uruchamia wątek w tle."""
        self._thread.start()

    def stop(self) -> None:
        """Zatrzymuje wątek i czeka na jego zakończenie."""
        self._stop_event.set()
        if self._thread.is_alive():
            self._thread.join(timeout=10)

    def _run(self) -> None:
        """Pętla robocza; błąd bazy jest logowany, a pętla działa dalej.

        Chwilowa niedostępność MySQL nie może zabić wątku, bo propozycje
        przestałyby się pojawiać do restartu API.
        """
        while not self._stop_event.is_set():
            try:
                self._matcher.expire_stale_proposals()
                self._matcher.create_new_proposals()
            except Exception:
                logger.exception(
                    "Nie udało się przeszukać sygnałów rzeczywistego handlu."
                )
            self._stop_event.wait(PROPOSAL_SCAN_INTERVAL_SECONDS)
