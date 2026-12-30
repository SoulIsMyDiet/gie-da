"""Usuwa jednorazowy kod autoryzacji z dziennika żądań HTTP."""

# Backend
from __future__ import annotations

import logging


class CallbackQueryRedactionFilter(logging.Filter):
    """Ukrywa parametry adresu ``/callback`` w logach serwera."""

    def filter(self, record: logging.LogRecord) -> bool:
        """Zastępuje parametry adresu callback i przepuszcza wpis dalej.

        Args:
            record: Wpis loggera ``uvicorn.access``.

        Returns:
            Zawsze ``True`` - wpis jest zapisywany, ale bez kodu.
        """
        arguments = record.args
        # Uvicorn: (adres klienta, metoda, ścieżka, wersja HTTP, status).
        if (
            isinstance(arguments, tuple)
            and len(arguments) > 2
            and str(arguments[2]).startswith("/callback?")
        ):
            record.args = (
                *arguments[:2],
                "/callback?[ukryte]",
                *arguments[3:],
            )
        return True


def install_callback_log_redaction() -> None:
    """Włącza ukrywanie kodu; wielokrotne wywołanie nie dodaje kopii filtra."""
    access_logger = logging.getLogger("uvicorn.access")
    if not any(
        isinstance(item, CallbackQueryRedactionFilter)
        for item in access_logger.filters
    ):
        access_logger.addFilter(CallbackQueryRedactionFilter())
