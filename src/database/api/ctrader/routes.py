"""Endpointy HTTP integracji cTrader (tylko odczyt, bez zleceń).

Odpowiedzi dla aplikacji C++ to zwykły tekst: wiersze ``klucz<TAB>wartość``.
"""

# Backend
from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, PlainTextResponse

from .accounts.service import CTraderAccount
from .auth.oauth import CTraderOAuthError
from .auth.session_service import CTraderAuthorizationRequiredError
from .auth.token_store import CTraderTokenStoreError
from .callback_page import render_callback_page
from .config import CTraderConfigurationError
from .dependencies import (
    get_account_service,
    get_config,
    get_session_service,
    get_symbol_service,
)
from .instruments.service import CTraderInstrument
from .transport.client import CTraderApiError

logger = logging.getLogger(__name__)
router = APIRouter()

SETUP_ERRORS = (CTraderConfigurationError, CTraderTokenStoreError)


def _tab_line(key: str, value: object) -> str:
    """Buduje jeden wiersz odpowiedzi; usuwa znaki psujące format."""
    text = str(value).replace("\t", " ").replace("\r", " ").replace("\n", " ")
    return f"{key}\t{text}\n"


@router.get("/api/ctrader/signal-sounds", response_class=PlainTextResponse)
def ctrader_signal_sounds(request: Request) -> str:
    """Podaje i zeruje liczbę nowych sygnałów cTrader do zagrania dźwięku.

    Returns:
        Jeden wiersz z liczbą.
    """
    counter = getattr(request.app.state, "ctrader_sounds", None)
    return f"{counter.take() if counter is not None else 0}\n"


@router.get("/api/ctrader/status", response_class=PlainTextResponse)
def ctrader_status(request: Request = None) -> str:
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
        worker = getattr(
            getattr(getattr(request, "app", None), "state", None),
            "ctrader_candle_worker",
            None,
        )
        if worker is not None and not message:
            message = worker.status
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


@router.get("/api/ctrader/accounts", response_class=PlainTextResponse)
def ctrader_accounts() -> str:
    """Zwraca rachunki bieżącego środowiska.

    Returns:
        Wiersze ``id<TAB>login<TAB>broker<TAB>wybrany``.

    Raises:
        HTTPException: 409 bez autoryzacji, 502 gdy cTrader odmawia lub nie
            odpowiada, 503 przy błędnej konfiguracji.
    """
    with _translate_errors():
        accounts = get_account_service().list_accounts()
        session = get_session_service().current_session()
    selected = session.account_id if session else None
    return "".join(
        _account_line(item, item.account_id == selected) for item in accounts
    )


@router.put("/api/ctrader/account", response_class=PlainTextResponse)
def select_ctrader_account(account_id: int) -> str:
    """Uwierzytelnia i zapisuje rachunek używany do pobierania danych.

    Args:
        account_id: Identyfikator z listy rachunków.

    Returns:
        Wiersz wybranego rachunku.

    Raises:
        HTTPException: Kody jak w ``ctrader_accounts``.
    """
    with _translate_errors():
        account = get_account_service().select_account(account_id)
    return _account_line(account, True)


@router.get("/api/ctrader/instruments", response_class=PlainTextResponse)
def ctrader_instruments() -> str:
    """Zwraca tabelę mapowania instrumentów wraz z dostępnością.

    Returns:
        Wiersze ``ibkr, zapis, cTrader, id, dostępny, miejsca, uwaga``
        rozdzielone tabulatorem.

    Raises:
        HTTPException: Kody jak w ``ctrader_accounts``.
    """
    with _translate_errors():
        instruments = get_symbol_service().list_instruments()
    return "".join(_instrument_line(item) for item in instruments)


def _instrument_line(instrument: CTraderInstrument) -> str:
    """Buduje wiersz opisujący instrument (teksty są stałe, bez tabulatorów)."""
    mapping = instrument.mapping
    fields = (
        mapping.ibkr_symbol,
        mapping.storage_symbol,
        mapping.ctrader_name or "",
        "" if instrument.symbol_id is None else instrument.symbol_id,
        int(instrument.available),
        "" if instrument.digits is None else instrument.digits,
        mapping.note,
    )
    return "\t".join(str(field) for field in fields) + "\n"


def _account_line(account: CTraderAccount, selected: bool) -> str:
    """Buduje wiersz opisujący rachunek."""
    broker = account.broker_name.replace("\t", " ").replace("\n", " ")
    return f"{account.account_id}\t{account.login}\t{broker}\t{int(selected)}\n"


@contextmanager
def _translate_errors() -> Iterator[None]:
    """Zamienia błędy integracji na odpowiedzi HTTP z polskim opisem.

    Raises:
        HTTPException: Z kodem zależnym od rodzaju błędu.
    """
    try:
        yield
    except CTraderAuthorizationRequiredError as error:
        raise HTTPException(status_code=409, detail=str(error)) from None
    except (CTraderApiError, CTraderOAuthError) as error:
        logger.warning("Błąd cTrader: %s", error)
        raise HTTPException(status_code=502, detail=str(error)) from None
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
