"""Endpointy API modułu rzeczywistego handlu (filtry i propozycje)."""

# Backend
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Dict, List, Optional

import mysql.connector
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from real_trading.comparison import encode_row, encode_summary
from real_trading.comparison_repository import MAX_TABLE_ROWS
from real_trading.filter_encoding import encode_filter_row
from real_trading.filter_repository import (
    FilterNameConflictError,
    FilterNotFoundError,
)
from real_trading.order_repository import OrderAlreadyExistsError
from real_trading.proposal_encoding import encode_proposal_row
from real_trading.schema import ORDER_STATUSES

router = APIRouter(prefix="/api/real-trading")


class FilterRequest(BaseModel):
    """Dane filtra przesyłane przez widok „Rzeczywisty handel”."""

    name: str = Field(min_length=1, max_length=100)
    filters: Dict[str, List[str]] = Field(default_factory=dict)
    max_signal_age_seconds: int = Field(default=300, ge=30, le=3600)
    default_amount_pln: Decimal = Field(default=Decimal("10"), gt=0)
    is_active: bool = False


class ActiveRequest(BaseModel):
    """Żądanie włączenia lub wyłączenia filtra."""

    active: bool


class AmountRequest(BaseModel):
    """Kwota przeznaczona na transakcję, w PLN."""

    amount_pln: Decimal = Field(gt=0, le=Decimal("1000000"))


class NoteRequest(BaseModel):
    """Opcjonalna notatka do decyzji."""

    note: Optional[str] = Field(default=None, max_length=500)


class EventRequest(BaseModel):
    """Zdarzenie zgłoszone przez klienta (np. odpowiedź IBKR)."""

    event_type: str = Field(min_length=1, max_length=64)
    details: Optional[str] = Field(default=None, max_length=4000)
    proposal_id: Optional[int] = Field(default=None, ge=1)
    order_id: Optional[int] = Field(default=None, ge=1)


class OrderCreateRequest(BaseModel):
    """Zlecenie zapisywane w bazie tuż przed wysyłką do IBKR."""

    proposal_id: int = Field(ge=1)
    environment: str = Field(pattern="^(paper|live)$")
    account_id: str = Field(min_length=1, max_length=32)
    order_ref: str = Field(min_length=1, max_length=64)
    entry_order_id: int
    take_profit_order_id: int
    stop_loss_order_id: int
    amount_pln: Decimal = Field(gt=0, le=Decimal("1000000"))
    fx_rate_to_pln: Optional[Decimal] = None
    currency: str = Field(min_length=1, max_length=8)
    quantity: Decimal = Field(gt=0)
    planned_entry_price: Optional[Decimal] = Field(default=None, gt=0)
    contract_multiplier: Optional[Decimal] = Field(default=None, gt=0)
    entry_limit_price: Decimal = Field(gt=0)
    take_profit_price: Decimal = Field(gt=0)
    stop_loss_price: Decimal = Field(gt=0)
    quote_bid: Optional[Decimal] = None
    quote_ask: Optional[Decimal] = None
    quote_received_at_ms: Optional[int] = None


class OrderStatusRequest(BaseModel):
    """Zmiana statusu zlecenia zgłoszona przez klienta IBKR."""

    order_ref: str = Field(min_length=1, max_length=64)
    status: str
    ib_status: Optional[str] = Field(default=None, max_length=32)
    filled_quantity: Optional[Decimal] = Field(default=None, ge=0)
    perm_id: Optional[int] = None
    error: Optional[str] = Field(default=None, max_length=500)
    mark_submitted: bool = False


class ExecutionRequest(BaseModel):
    """Realizacja (także częściowa) odebrana z IBKR."""

    order_ref: str = Field(min_length=1, max_length=64)
    exec_id: str = Field(min_length=1, max_length=64)
    ib_order_id: Optional[int] = None
    side: str = Field(min_length=1, max_length=8)
    quantity: Decimal = Field(gt=0)
    price: Decimal = Field(gt=0)
    executed_at_ms: int = Field(gt=0)


class CommissionRequest(BaseModel):
    """Prowizja przypisana do realizacji."""

    exec_id: str = Field(min_length=1, max_length=64)
    commission: Decimal = Field(ge=0)
    currency: str = Field(min_length=1, max_length=8)


def _database_error(action: str) -> HTTPException:
    """Zwraca jednolity błąd 503 dla awarii bazy."""
    return HTTPException(
        status_code=503, detail=f"Nie można {action}: błąd bazy danych."
    )


@router.get("/filters")
def list_filters(request: Request) -> dict:
    """Zwraca wszystkie filtry rzeczywistego handlu."""
    try:
        return {"filters": request.app.state.real_trade_filters.list_filters()}
    except mysql.connector.Error as error:
        raise _database_error("odczytać filtrów") from error


@router.get("/filters/table", response_class=Response)
def filters_table(request: Request) -> Response:
    """Zwraca filtry w TSV (format wygodny dla klienta C++ bez parsera JSON)."""
    try:
        rows = request.app.state.real_trade_filters.list_filters()
    except mysql.connector.Error as error:
        raise _database_error("odczytać filtrów") from error
    return Response(
        content="\n".join(encode_filter_row(row) for row in rows),
        media_type="text/tab-separated-values; charset=utf-8",
    )


@router.post("/filters", status_code=201)
def create_filter(payload: FilterRequest, request: Request) -> dict:
    """Tworzy filtr; 422 – błędne kryteria, 409 – zajęta nazwa."""
    try:
        filter_id = request.app.state.real_trade_filters.create_filter(
            payload.name, payload.filters, payload.max_signal_age_seconds,
            payload.default_amount_pln, payload.is_active,
        )
    except FilterNameConflictError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except mysql.connector.Error as error:
        raise _database_error("zapisać filtra") from error
    return {"id": filter_id}


@router.put("/filters/{filter_id}")
def update_filter(
    filter_id: int, payload: FilterRequest, request: Request
) -> dict:
    """Edytuje filtr; aktywność zmienia się osobnym endpointem."""
    try:
        request.app.state.real_trade_filters.update_filter(
            filter_id, payload.name, payload.filters,
            payload.max_signal_age_seconds, payload.default_amount_pln,
        )
    except FilterNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except FilterNameConflictError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except mysql.connector.Error as error:
        raise _database_error("zapisać filtra") from error
    return {"updated": True}


@router.post("/filters/{filter_id}/active")
def set_filter_active(
    filter_id: int, payload: ActiveRequest, request: Request
) -> dict:
    """Aktywuje lub dezaktywuje filtr (aktywacja obejmuje tylko nowe sygnały)."""
    try:
        request.app.state.real_trade_filters.set_active(
            filter_id, payload.active
        )
    except FilterNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except mysql.connector.Error as error:
        raise _database_error("zmienić stanu filtra") from error
    return {"active": payload.active}


@router.get("/proposals/pending")
def pending_proposals(request: Request) -> dict:
    """Zwraca propozycje, których okno nie zostało jeszcze pokazane."""
    try:
        return {
            "proposals":
                request.app.state.real_trade_proposals.list_unpresented()
        }
    except mysql.connector.Error as error:
        raise _database_error("odczytać propozycji") from error


@router.get("/proposals/pending/table", response_class=Response)
def pending_proposals_table(request: Request) -> Response:
    """Zwraca niepokazane propozycje w TSV wraz z kwotą domyślną filtra."""
    try:
        proposals = request.app.state.real_trade_proposals.list_unpresented()
        amounts = {
            row["id"]: row["default_amount_pln"]
            for row in request.app.state.real_trade_filters.list_filters()
        }
    except mysql.connector.Error as error:
        raise _database_error("odczytać propozycji") from error
    return Response(
        content="\n".join(
            encode_proposal_row(row, amounts.get(row["filter_id"]))
            for row in proposals
        ),
        media_type="text/tab-separated-values; charset=utf-8",
    )


@router.get("/proposals/{proposal_id}")
def get_proposal(proposal_id: int, request: Request) -> dict:
    """Zwraca jedną propozycję albo 404."""
    try:
        proposal = request.app.state.real_trade_proposals.get(proposal_id)
    except mysql.connector.Error as error:
        raise _database_error("odczytać propozycji") from error
    if proposal is None:
        raise HTTPException(status_code=404, detail="Propozycja nie istnieje.")
    return proposal


def _require_transition(changed: bool, message: str) -> dict:
    """Zamienia nieudaną zmianę stanu na błąd 409."""
    if not changed:
        raise HTTPException(status_code=409, detail=message)
    return {"ok": True}


@router.post("/proposals/{proposal_id}/presented")
def mark_presented(proposal_id: int, request: Request) -> dict:
    """Potwierdza pokazanie okna; 409, gdy propozycja była już obsłużona."""
    try:
        changed = request.app.state.real_trade_proposals.mark_presented(
            proposal_id
        )
    except mysql.connector.Error as error:
        raise _database_error("zapisać stanu propozycji") from error
    return _require_transition(
        changed, "Propozycja została już pokazana lub straciła ważność."
    )


@router.post("/proposals/{proposal_id}/decline")
def decline_proposal(
    proposal_id: int, payload: NoteRequest, request: Request
) -> dict:
    """Zapisuje odrzucenie propozycji; żadne zlecenie nie powstaje."""
    try:
        changed = request.app.state.real_trade_proposals.decline(
            proposal_id, payload.note
        )
    except mysql.connector.Error as error:
        raise _database_error("zapisać odrzucenia") from error
    return _require_transition(
        changed, "Propozycja nie oczekuje już na decyzję."
    )


@router.post("/proposals/{proposal_id}/claim")
def claim_proposal(
    proposal_id: int, payload: AmountRequest, request: Request
) -> dict:
    """Blokuje propozycję do zatwierdzenia (ochrona przed duplikatem)."""
    try:
        changed = request.app.state.real_trade_proposals.claim_for_approval(
            proposal_id, payload.amount_pln
        )
    except mysql.connector.Error as error:
        raise _database_error("zablokować propozycji") from error
    return _require_transition(
        changed, "Propozycja wygasła albo została już zatwierdzona."
    )


@router.post("/proposals/{proposal_id}/finish")
def finish_proposal(
    proposal_id: int, ordered: bool, payload: NoteRequest, request: Request
) -> dict:
    """Kończy zatwierdzanie jako ``ordered`` lub ``rejected``."""
    try:
        changed = request.app.state.real_trade_proposals.finish_approval(
            proposal_id, ordered, payload.note
        )
    except mysql.connector.Error as error:
        raise _database_error("zakończyć zatwierdzania") from error
    return _require_transition(changed, "Propozycja nie jest zatwierdzana.")


@router.post("/events", status_code=201)
def record_event(payload: EventRequest, request: Request) -> dict:
    """Zapisuje zdarzenie klienta w dzienniku (bez haseł i kodów)."""
    try:
        request.app.state.real_trade_proposals.record_event(
            payload.event_type, payload.details, payload.proposal_id,
            payload.order_id,
        )
    except mysql.connector.Error as error:
        raise _database_error("zapisać zdarzenia") from error
    return {"ok": True}


@router.post("/orders", status_code=201)
def create_order(payload: OrderCreateRequest, request: Request) -> dict:
    """Zapisuje zlecenie przed wysyłką; 409, gdy propozycja ma już zlecenie."""
    try:
        order_id = request.app.state.real_trade_orders.create_order(
            payload.proposal_id, payload.model_dump()
            if hasattr(payload, "model_dump") else payload.dict()
        )
    except OrderAlreadyExistsError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except mysql.connector.Error as error:
        raise _database_error("zapisać zlecenia") from error
    return {"id": order_id}


@router.post("/orders/status")
def update_order_status(
    payload: OrderStatusRequest, request: Request
) -> dict:
    """Zapisuje status zlecenia; 404, gdy referencja jest nieznana."""
    if payload.status not in ORDER_STATUSES:
        raise HTTPException(status_code=422, detail="Nieznany status zlecenia.")
    try:
        found = request.app.state.real_trade_orders.update_status(
            payload.order_ref, payload.status, payload.ib_status,
            payload.filled_quantity, payload.perm_id, payload.error,
            payload.mark_submitted,
        )
    except mysql.connector.Error as error:
        raise _database_error("zapisać statusu zlecenia") from error
    if not found:
        raise HTTPException(status_code=404, detail="Nieznane zlecenie.")
    return {"ok": True}


@router.post("/orders/executions")
def add_execution(payload: ExecutionRequest, request: Request) -> dict:
    """Zapisuje realizację; powtórzone ``exec_id`` jest bezpiecznie pomijane."""
    try:
        found = request.app.state.real_trade_orders.add_execution(
            payload.order_ref,
            {
                "exec_id": payload.exec_id,
                "ib_order_id": payload.ib_order_id,
                "side": payload.side,
                "quantity": payload.quantity,
                "price": payload.price,
                "executed_at_ms": payload.executed_at_ms,
            },
        )
    except mysql.connector.Error as error:
        raise _database_error("zapisać realizacji") from error
    if not found:
        raise HTTPException(status_code=404, detail="Nieznane zlecenie.")
    return {"ok": True}


@router.post("/orders/commissions")
def set_commission(payload: CommissionRequest, request: Request) -> dict:
    """Zapisuje prowizję; 404, gdy realizacja nie została jeszcze zapisana."""
    try:
        found = request.app.state.real_trade_orders.set_commission(
            payload.exec_id, payload.commission, payload.currency
        )
    except mysql.connector.Error as error:
        raise _database_error("zapisać prowizji") from error
    if not found:
        raise HTTPException(status_code=404, detail="Nieznana realizacja.")
    return {"ok": True}


@router.get("/comparison/table", response_class=Response)
def comparison_table(
    request: Request,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    algorithm: Optional[str] = None,
    product: Optional[str] = None,
    direction: Optional[str] = None,
    environment: Optional[str] = None,
    status: Optional[str] = None,
    result: Optional[str] = None,
    slippage_kind: Optional[str] = None,
) -> Response:
    """Porównanie LIVE / symulacja (TSV): linia podsumowania i wiersze.

    Pierwsza linia to podsumowanie z całego zbioru po filtrach, kolejne
    to do 500 najnowszych wierszy.

    :param date_from: Data początkowa sygnału ``RRRR-MM-DD``.
    :param date_to: Data końcowa sygnału ``RRRR-MM-DD``.
    :raises HTTPException: 422 przy błędnym filtrze, 503 przy błędzie bazy.
    """
    for name, value in (("date_from", date_from), ("date_to", date_to)):
        if value:
            try:
                datetime.strptime(value, "%Y-%m-%d")
            except ValueError:
                raise HTTPException(
                    status_code=422,
                    detail=f"Pole {name} musi mieć format RRRR-MM-DD.",
                )
    filters = {
        "date_from": date_from, "date_to": date_to, "algorithm": algorithm,
        "product": product, "direction": direction,
        "environment": environment, "status": status, "result": result,
        "slippage_kind": slippage_kind,
    }
    try:
        rows, summary = request.app.state.real_trade_comparison.load(filters)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except mysql.connector.Error as error:
        raise _database_error("odczytać porównania") from error
    shown = rows[:MAX_TABLE_ROWS]
    lines = [encode_summary(summary, len(shown))]
    lines.extend(encode_row(row) for row in shown)
    return Response(
        content="\n".join(lines), media_type="text/tab-separated-values"
    )


@router.get("/orders/unresolved/table", response_class=Response)
def unresolved_orders_table(request: Request) -> Response:
    """Zlecenia do uzgodnienia z IBKR (TSV: id, propozycja, ref, status, ...)."""
    try:
        orders = request.app.state.real_trade_orders.list_unresolved()
    except mysql.connector.Error as error:
        raise _database_error("odczytać zleceń") from error
    lines = [
        "\t".join(
            str(order[key]) if order[key] is not None else ""
            for key in (
                "id", "proposal_id", "order_ref", "status",
                "entry_order_id", "age_seconds",
            )
        )
        for order in orders
    ]
    return Response(
        content="\n".join(lines), media_type="text/tab-separated-values"
    )
