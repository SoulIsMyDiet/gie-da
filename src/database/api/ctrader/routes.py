"""Endpointy HTTP integracji cTrader (tylko odczyt, bez zleceń).

Odpowiedzi dla aplikacji C++ to zwykły tekst: wiersze ``klucz<TAB>wartość``.
"""

# Backend
from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse, PlainTextResponse

from .auth.oauth import CTraderOAuthError
from .auth.session_service import CTraderAuthorizationRequiredError
from .auth.token_store import CTraderTokenStoreError
from .callback_page import render_callback_page
from .config import CTraderConfigurationError
from .dependencies import get_config, get_session_service

logger = logging.getLogger(__name__)
router = APIRouter()

SETUP_ERRORS = (CTraderConfigurationError, CTraderTokenStoreError)


def _tab_line(key: str, value: object) -> str:
    """Buduje jeden wiersz odpowiedzi; usuwa znaki psujące format."""
    text = str(value).replace("\t", " ").replace("\r", " ").replace("\n", " ")
    return f"{key}\t{text}\n"


@router.get("/api/ctrader/status", response_class=PlainTextResponse)
def ctrader_status() -> str:
    """Opisuje stan konfiguracji i autoryzacji, bez żadnych sekretów.

    Returns:
        Wiersze ``environment``, ``authorized``, ``account`` i ``message``.
    """
    environment, authorized, account, message = "?", False, "", ""
    try:
        environment = get_config().environment
        session = get_session_service().current_session()
        if session is None:
            message = "Wymagana autoryzacja."
        else:
            authorized = True
            if session.account_environment == environment:
                account = str(session.account_login or "")
    except SETUP_ERRORS as error:
        message = str(error)
    return (
        _tab_line("environment", environment)
        + _tab_line("authorized", int(authorized))
        + _tab_line("account", account)
        + _tab_line("message", message)
    )


@router.post("/api/ctrader/authorization", response_class=PlainTextResponse)
def start_ctrader_authorization() -> str:
    """Rozpoczyna logowanie i zwraca adres do otwarcia w przeglądarce.

    Raises:
        HTTPException: 503, gdy konfiguracja jest niepełna lub błędna.
    """
    try:
        return get_session_service().begin_authorization()
    except SETUP_ERRORS as error:
        raise HTTPException(status_code=503, detail=str(error)) from None


# Mix: endpoint wykonuje logikę i zwraca stronę dla przeglądarki.
@router.get("/callback", response_class=HTMLResponse)
def ctrader_callback(code: str = "", error: str = "") -> HTMLResponse:
    """Odbiera powrót z cTrader i zapisuje tokeny.

    Args:
        code: Jednorazowy kod autoryzacyjny.
        error: Kod błędu, gdy użytkownik odmówił dostępu.

    Returns:
        Stronę z informacją o sukcesie albo przyczynie niepowodzenia.
    """
    if error or not code:
        return _callback_failure(
            "cTrader nie udzielił dostępu (brak kodu autoryzacji)."
        )
    try:
        get_session_service().complete_authorization(code)
    except (
        CTraderAuthorizationRequiredError,
        CTraderOAuthError,
        *SETUP_ERRORS,
    ) as failure:
        logger.warning("Autoryzacja cTrader nieudana: %s", failure)
        return _callback_failure(str(failure))
    return HTMLResponse(
        render_callback_page(
            "Autoryzacja udana",
            "Możesz zamknąć kartę i wrócić do programu.",
        )
    )


def _callback_failure(message: str) -> HTMLResponse:
    """Zwraca stronę błędu z kodem HTTP 400."""
    return HTMLResponse(
        render_callback_page("Autoryzacja nieudana", message), status_code=400
    )
