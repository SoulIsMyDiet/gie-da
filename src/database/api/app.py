"""Lokalne API zapisujące świece rynkowe w MySQL."""

# Backend
import copy
import importlib.util
import json
import logging
import math
import os
import subprocess
import sys
import time
from contextlib import asynccontextmanager
from datetime import date, datetime, time as datetime_time, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext
from pathlib import Path
from threading import Event, Lock, Thread
from types import SimpleNamespace
from typing import Any, Callable, Literal
from zoneinfo import ZoneInfo
from urllib.parse import quote

import mysql.connector
from fastapi import FastAPI, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from error_file_logging import configure_error_file_logging  # noqa: E402
from todo_repository import TodoRepository  # noqa: E402
from algorithm_registry import ALGORITHM_REGISTRY_SEEDS  # noqa: E402
from transaction_variant_report_sql import build_report_from_clause  # noqa: E402
from transaction_variant_definitions import (  # noqa: E402
    ORIGINAL_VARIANT,
    validate_variant_key,
)
from transaction_report_filters import (  # noqa: E402
    build_date_conditions,
    build_time_conditions,
    build_transaction_filter_conditions,
    SIGNAL_ERA_HIDDEN_VALUES,
    validate_time_range,
)
from transaction_reason_symbols import (  # noqa: E402
    LEGACY_REASON_FILTER_VALUE,
    extract_symbolic_reason_symbols,
    fetch_reason_symbol_catalog,
    is_symbolic_reason_prompt_version,
)
from transaction_report_catalog import (  # noqa: E402
    ANALYZED_METRICS,
    GROUPING_DIMENSIONS,
    MAX_GROUP_LEVELS,
)
from transaction_report_pdf import MissingReportFontError  # noqa: E402
from transaction_report_service import TransactionExportService  # noqa: E402
from real_trading.comparison_repository import (  # noqa: E402
    ComparisonRepository,
)
from real_trading.filter_repository import (  # noqa: E402
    RealTradeFilterRepository,
)
from real_trading.order_repository import (  # noqa: E402
    RealTradeOrderRepository,
)
from real_trading.proposal_matcher import (  # noqa: E402
    RealTradeProposalMatcher,
)
from real_trading.proposal_repository import (  # noqa: E402
    RealTradeProposalRepository,
)
from real_trading.proposal_worker import (  # noqa: E402
    RealTradeProposalWorker,
)
from real_trading.routes import router as real_trading_router  # noqa: E402
from real_trading.schema import (  # noqa: E402
    initialize_schema as initialize_real_trading_schema,
)
from transaction_pip_distance import (  # noqa: E402
    TP_SL_DISTANCE_COLUMN_KEY,
    TP_SL_DISTANCE_RAW_SQL,
    format_raw_price_distances,
)
from transaction_start_time import (  # noqa: E402
    DAX40_SIGNAL_PRODUCT_NAMES,
    LEGACY_DAX40_SIGNAL_MAX_ID,
)
from transaction_details_repository import (  # noqa: E402
    TransactionDetailsRepository,
)
from transaction_details_serializer import (  # noqa: E402
    encode_line,
    serialize_transaction_details,
)
from ctrader.auth.log_redaction import install_callback_log_redaction
from ctrader.auth.token_store import CTraderTokenStoreError
from ctrader.candles.worker import CTraderCandleWorker
from ctrader.comparison import build_comparison_source as build_ctrader_comparison_source
from ctrader.config import CTraderConfigurationError
from ctrader.dependencies import get_candle_worker as get_ctrader_candle_worker
from ctrader.dependencies import get_config as get_ctrader_config
from ctrader.routes import router as ctrader_router
from ctrader.schema import initialize_schema as initialize_ctrader_schema  # noqa: E402
from ctrader.signal_view import create_signal_candle_view  # noqa: E402
from ctrader.repository import CTraderCandleRecord  # noqa: E402
from ctrader.strategy.sounds import SignalSoundCounter  # noqa: E402
from ctrader.strategy.trigger import (  # noqa: E402
    CTraderStrategyTrigger,
    strategy_symbol,
)
from signal_candle_source import (  # noqa: E402
    ACTIVE_SOURCE_VARIABLE,
    CandleSource,
    active_candle_source,
    ctrader_environment,
)

# Ustawiane przed załadowaniem algorytmów - ich zapisy czytają tę zmienną.
os.environ[ACTIVE_SOURCE_VARIABLE] = active_candle_source().value

# Backend
TRANSACTION_REPORT_COLUMNS = {
    "signal_datetime": {
        "expression": "s.`datetime`",
        "summary": None,
        "weight": 4,
        "filter": "exact",
    },
    "signal_id": {
        "expression": "s.id",
        "summary": None,
        "weight": 2,
        "filter": "exact",
    },
    "transaction_id": {
        "expression": "t.id",
        "summary": None,
        "weight": 2,
        "filter": "exact",
    },
    "product": {
        "expression": "s.product",
        "summary": None,
        "weight": 2,
        "filter": "exact",
    },
    "algorithm_name": {
        "expression": "s.algorithm_name",
        "summary": None,
        "weight": 4,
        "filter": "exact",
    },
    "signal_status": {
        "expression": "s.`signal`",
        "summary": None,
        "weight": 2,
        "filter": "exact",
    },
    "saldo_20_aggr_candles": {
        "expression": "p.saldo_20_aggr_candles",
        "summary": "AVG",
        "weight": 2,
        "filter": "sign",
    },
    "best_candle_20_minute": {
        "expression": "p.best_candle_20_minute",
        "summary": "AVG",
        "weight": 1,
        "filter": "exact",
    },
    "deal_20": {
        "expression": "p.`100zl_deal_20`",
        "summary": "SUM",
        "weight": 2,
        "filter": "sign",
    },
    "saldo_60_aggr_candles": {
        "expression": "p.saldo_60_aggr_candles",
        "summary": "AVG",
        "weight": 2,
        "filter": "sign",
    },
    "best_candle_60_minute": {
        "expression": "p.best_candle_60_minute",
        "summary": "AVG",
        "weight": 1,
        "filter": "exact",
    },
    "deal_60": {
        "expression": "p.`100zl_deal_60`",
        "summary": "SUM",
        "weight": 2,
        "filter": "sign",
    },
    "average_saldo_20_minutes": {
        "expression": "p.average_saldo_20_minutes",
        "summary": "AVG",
        "weight": 4,
        "filter": "sign",
    },
    "average_saldo_60_minutes": {
        "expression": "p.average_saldo_60_minutes",
        "summary": "AVG",
        "weight": 4,
        "filter": "sign",
    },
    "average_saldo_20_minutes_100zl": {
        "expression": "p.average_saldo_20_minutes",
        "summary": "AVG",
        "additional_summary": "SUM",
        "weight": 2,
        "filter": "sign",
    },
    "average_saldo_60_minutes_100zl": {
        "expression": "p.average_saldo_60_minutes",
        "summary": "AVG",
        "additional_summary": "SUM",
        "weight": 2,
        "filter": "sign",
    },
    "selected_candle_balance": {
        "expression": "p.saldo1can",
        "summary": "SUM",
        "weight": 4,
        "filter": "sign",
    },
    "ai_name": {
        "expression": "ad.ai_name",
        "summary": None,
        "weight": 4,
        "filter": "exact",
    },
    "mode": {
        "expression": "ad.`mode`",
        "summary": None,
        "weight": 2,
        "filter": "exact",
    },
    "ai_decision_status": {
        "expression": "t.ai_decision_status",
        "summary": None,
        "weight": 2,
        "filter": "exact",
    },
    "ai_pts": {
        "expression": "ad.ai_pts",
        "summary": "AVG",
        "weight": 1,
        "filter": "range",
    },
    "ai_decision": {
        "expression": "ad.ai_decision",
        "summary": None,
        "weight": 2,
        "filter": "exact",
    },
    "verification_prompt_version": {
        "expression": (
            "COALESCE(CONCAT(pv.major_version, '.', pv.minor_version), '-')"
        ),
        "summary": None,
        "weight": 1,
        "filter": "exact",
    },
    "verifier_id": {
        "expression": "t.verifier_id",
        "summary": None,
        "weight": 2,
        "filter": "exact",
    },
    "ai_decision_reason_msg": {
        "expression": "ad.ai_decision_reason_msg",
        "summary": None,
        "weight": 4,
        "filter": "exact",
    },
    "transaction_saldo": {
        "expression": "t.transaction_saldo",
        "summary": "AVG",
        "weight": 4,
        "filter": "sign",
    },
    "transaction_100zl_deal": {
        "expression": "t.transaction_100zl_deal",
        "summary": "SUM",
        "weight": 2,
        "filter": "sign",
    },
    "time_to_open": {
        "expression": "t.time_to_open",
        "summary": "AVG",
        "weight": 1,
        "filter": "range",
    },
    "time_from_open_to_close": {
        "expression": "t.time_from_open_to_close",
        "summary": "AVG",
        "weight": 1,
        "filter": "range",
    },
    "transaction_status": {
        "expression": "t.transaction_status",
        "summary": None,
        "weight": 2,
        "filter": "exact",
    },
    "average_spread": {
        "expression": "p.average_spread",
        "summary": None,
        "weight": 4,
        "filter": "exact",
    },
    "true_spread": {
        "expression": "t.true_spread",
        "summary": "AVG",
        "weight": 4,
        "filter": "exact",
    },
    # Jedna kolumna z trzema powiązanymi wartościami; tekst składa Python.
    TP_SL_DISTANCE_COLUMN_KEY: {
        "expression": TP_SL_DISTANCE_RAW_SQL,
        "summary": None,
        "weight": 8,
        "filter": "none",
    },
}

# Backend: tabela Transakcje łączy spready, a pozostałe raporty zachowują
# osobne surowe pola average_spread i true_spread.
TRANSACTION_PAGE_COLUMNS = {
    column_name: definition
    for column_name, definition in TRANSACTION_REPORT_COLUMNS.items()
    if column_name not in {"average_spread", "true_spread"}
}
TRANSACTION_PAGE_COLUMNS["spread"] = {
    "expression": "COALESCE(t.true_spread, p.average_spread)",
    "summary": "AVG",
    "weight": 4,
    "filter": "exact",
}
# Backend: klient odróżnia źródła bez dodawania widocznej kolumny.
TRANSACTION_SPREAD_SOURCE_EXPRESSION = """
    CASE
        WHEN t.true_spread IS NOT NULL THEN 'transactions'
        WHEN p.average_spread IS NOT NULL THEN 'signal_potential'
        ELSE 'missing'
    END
"""

TRANSACTION_REPORT_STATIC_OPTIONS = {
    "signal_era": [
        ("ibkr", "IBKR"),
        ("ctrader", "cTrader"),
        ("legacy", "Legacy (12 Data)"),
        ("old_dax40", "Stare DAX 40"),
    ],
    "signal_status": [("long", "Long"), ("short", "Short")],
    "saldo_20_aggr_candles": [
        ("positive", "Dodatnie (w tym 0)"),
        ("negative", "Ujemne"),
    ],
    "best_candle_20_minute": [
        (str(minute), str(minute)) for minute in range(1, 21)
    ],
    "deal_20": [
        ("positive", "Dodatnie (w tym 0)"),
        ("negative", "Ujemne"),
    ],
    "saldo_60_aggr_candles": [
        ("positive", "Dodatnie (w tym 0)"),
        ("negative", "Ujemne"),
    ],
    "best_candle_60_minute": [
        (str(minute), str(minute)) for minute in range(1, 61)
    ],
    "deal_60": [
        ("positive", "Dodatnie (w tym 0)"),
        ("negative", "Ujemne"),
    ],
    "mode": [
        ("aggressive", "Aggressive"),
        ("moderate", "Moderate"),
    ],
    "ai_decision_status": [("long", "Long"), ("short", "Short")],
    "ai_pts": [
        ("1-20", "1–20"),
        ("21-40", "21–40"),
        ("41-60", "41–60"),
        ("61-80", "61–80"),
        ("81-100", "81–100"),
    ],
    "ai_decision": [
        ("accept", "Accept"),
        ("decline", "Decline"),
    ],
    "transaction_saldo": [
        ("positive", "Dodatnie (w tym 0)"),
        ("negative", "Ujemne"),
    ],
    "transaction_100zl_deal": [
        ("positive", "Dodatnie (w tym 0)"),
        ("negative", "Ujemne"),
    ],
    "time_to_open": [
        ("0", "0"),
        ("1-5", "1–5"),
        ("6-10", "6–10"),
        ("11-15", "11–15"),
        ("16-20", "16–20"),
        ("21+", "21+"),
    ],
    "time_from_open_to_close": [
        ("0", "0"),
        ("1-5", "1–5"),
        ("6-10", "6–10"),
        ("11-15", "11–15"),
        ("16-20", "16–20"),
        ("21+", "21+"),
    ],
    "transaction_status": [
        ("awaiting", "Awaiting"),
        ("in progress", "In progress"),
        ("closed", "Closed"),
        ("canceled", "Canceled"),
        ("no_data", "Brak danych"),
        ("error", "Błąd obliczeń"),
    ],
}

# Front: czytelne nazwy statusów wariantów pokazywane w tabeli zamiast kodów.
VARIANT_STATUS_DISPLAY_NAMES = {
    "no_data": "Brak danych",
    "error": "Błąd obliczeń",
}

# Backend: identyfikatory do tej granicy włącznie oznaczają sygnały legacy.
LEGACY_SIGNAL_MAX_ID = 5230


class TransactionReportRequest(BaseModel):
    """Opisuje wybrane kolumny raportu i wartości filtrów wielokrotnego wyboru."""

    columns: list[str] = Field(min_length=1, max_length=29)
    filters: dict[str, list[str]] = Field(default_factory=dict)
    candle_minute: int | None = Field(
        default=None, ge=1, le=60, strict=True
    )
    # Czy pokazać także transakcje bez wyliczonej wartości sygnału (20 min).
    include_pending_results: bool = Field(default=False, strict=True)
    # Wariant TP/SL pokazywany w tabeli (domyślnie oryginalna transakcja).
    variant: str = Field(default=ORIGINAL_VARIANT, max_length=32)


class TransactionExportRequest(BaseModel):
    """Opisuje filtry, grupowanie i wartości eksportu raportu transakcji."""

    # Warianty porównywane w raporcie PDF; paczka dla LLM zawsze ma wszystkie.
    variants: list[str] = Field(default_factory=lambda: [ORIGINAL_VARIANT], max_length=5)

    filters: dict[str, list[str]] = Field(default_factory=dict)
    group_by: list[str] = Field(
        default_factory=list, max_length=MAX_GROUP_LEVELS
    )
    metrics: list[str] = Field(
        default_factory=list, max_length=len(ANALYZED_METRICS)
    )
    # Czy dołączyć do paczki LLM uzasadnienia decyzji AI (zwiększa rozmiar).
    include_reasons: bool = Field(default=False, strict=True)


def _prepare_transaction_export(
    request: Request, export: TransactionExportRequest,
    start_date: date, end_date: date,
) -> TransactionExportService:
    """Sprawdza konfigurację eksportu i zwraca serwis eksportu.

    W odróżnieniu od tabeli filtry nie muszą dotyczyć wybranych kolumn,
    ale muszą należeć do znanych kolumn raportu.

    :param request: Żądanie z aktywnym repozytorium bazy.
    :param export: Konfiguracja eksportu.
    :param start_date: Początek zakresu dat.
    :param end_date: Koniec zakresu dat.
    :return: Serwis eksportu gotowy do użycia.
    :raises HTTPException: Z kodem 422 dla błędnej konfiguracji.
    """
    if end_date < start_date:
        raise HTTPException(
            status_code=422,
            detail="Data końcowa nie może być wcześniejsza niż data początkowa.",
        )
    for column_name, selected_values in export.filters.items():
        if column_name not in TRANSACTION_REPORT_COLUMNS and (
            column_name != "signal_era"
        ):
            raise HTTPException(
                status_code=422, detail="Filtr dotyczy nieznanej kolumny."
            )
        if len(selected_values) > 1000 or any(
            len(value) > 255 for value in selected_values
        ):
            raise HTTPException(
                status_code=422,
                detail="Filtr zawiera zbyt wiele lub zbyt długie wartości.",
            )
    for variant_key in export.variants:
        try:
            validate_variant_key(variant_key)
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
    if not export.variants or len(set(export.variants)) != len(export.variants):
        raise HTTPException(
            status_code=422,
            detail="Lista wariantów raportu musi być niepusta i bez powtórzeń.",
        )
    return request.app.state.repository.transaction_export_service()


def _run_transaction_export(action: Any) -> Any:
    """Wykonuje eksport i zamienia błędy na odpowiedzi HTTP.

    :param action: Funkcja bez argumentów wykonująca eksport.
    :return: Wynik funkcji eksportu.
    :raises HTTPException: 422 dla błędnych danych, 503 dla błędu bazy lub czcionki.
    """
    try:
        return action()
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except MissingReportFontError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    except mysql.connector.Error as error:
        raise HTTPException(
            status_code=503,
            detail="Nie udało się wygenerować eksportu z MySQL.",
        ) from error


class PromptContentRequest(BaseModel):
    """Zawiera pełną treść promptu przekazywaną przy jego zapisie."""

    content: str = Field(min_length=1)


class VerificationPromptPairAssignmentRequest(BaseModel):
    """Wskazuje wersję promptu przypisywaną do pary algorytm + dostawca AI."""

    algorithm_id: int = Field(ge=1, strict=True)
    provider_id: str = Field(min_length=1, max_length=64)
    prompt_version_id: int = Field(ge=1, strict=True)


class VerificationPromptPairIdentityRequest(BaseModel):
    """Wskazuje jedną parę algorytm + dostawca AI bez wersji."""

    algorithm_id: int = Field(ge=1, strict=True)
    provider_id: str = Field(min_length=1, max_length=64)


class VerificationPromptBulkAssignmentRequest(BaseModel):
    """Wskazuje jedną wersję i wszystkie pary objęte przypisaniem."""

    prompt_version_id: int = Field(ge=1, strict=True)
    pairs: list[VerificationPromptPairIdentityRequest]


class VerificationPromptVersionRequest(BaseModel):
    """Opisuje nową wersję promptu tworzoną na bazie istniejącej."""

    base_version_id: int = Field(ge=1, strict=True)
    content: str = Field(min_length=1)
    bump: Literal["minor"]
    algorithm_id: int | None = Field(default=None, ge=1, strict=True)
    provider_id: str | None = Field(default=None, min_length=1, max_length=64)


def _format_transaction_report_value(value: Any) -> str:
    """Zamienia wartość z MySQL na tekst używany w tabeli raportu.

    :param value: Wartość zwrócona przez sterownik MySQL.
    :return: Tekst pola albo pusty tekst dla wartości NULL.
    """
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S.%f")
    return str(value)


# Backend
def _format_transaction_report_cell(
    column_name: str,
    value: Any,
    *,
    reason_symbols: set[str] | None = None,
    prompt_version: tuple[Any, Any] | None = None,
) -> str:
    """Formatuje komórkę tabeli zależnie od kolumny raportu.

    :param column_name: Klucz kolumny raportu.
    :param value: Wartość zwrócona przez MySQL dla tej kolumny.
    :param reason_symbols: Symbole pobrane ze słownika bazy.
    :param prompt_version: Główna i podrzędna część wersji promptu AI.
    :return: Tekst komórki; "-" dla brakujących wartości w kolumnach wyliczanych.
    """
    if (
        column_name == "ai_decision_reason_msg"
        and reason_symbols
        and prompt_version is not None
        and is_symbolic_reason_prompt_version(*prompt_version)
    ):
        symbols = extract_symbolic_reason_symbols(value, reason_symbols)
        if symbols is not None:
            return ", ".join(symbols)
    if column_name == TP_SL_DISTANCE_COLUMN_KEY:
        return format_raw_price_distances(value)
    if column_name == "transaction_status" and value in VARIANT_STATUS_DISPLAY_NAMES:
        return VARIANT_STATUS_DISPLAY_NAMES[value]
    if value is None and column_name in {
        "average_saldo_20_minutes_100zl",
        "average_saldo_60_minutes_100zl",
    }:
        return "-"
    return _format_transaction_report_value(value)


def _format_positive_signal_percentage(
    positive_count: int, negative_count: int
) -> str:
    """Formatuje procent dodatnich i ujemnych wartości do podsumowania.

    Zera, NULL i wartości niewyliczone nie są przekazywane do tej funkcji,
    więc nie zwiększają mianownika.

    :param positive_count: Liczba wartości większych od zera.
    :param negative_count: Liczba wartości mniejszych od zera.
    :return: Tekst "+X% / -Y%" albo "-", gdy brak rozstrzygniętych wartości.
    """
    calculated_count = positive_count + negative_count
    if calculated_count == 0:
        return "-"
    positive_percent = Decimal(positive_count) * 100 / Decimal(calculated_count)
    negative_percent = Decimal(negative_count) * 100 / Decimal(calculated_count)
    return f"+{positive_percent:.2f}% / -{negative_percent:.2f}%"


# Backend
# Kolumny wartości średniego salda i surowe saldo, którego znak decyduje
# o procencie dodatnich sygnałów ŚREDNIO. Nie używamy tu salda maksymalnego
# ani wartości przeliczonej na 100 zł (obcięcie mogłoby zamienić mały
# wynik na zero).
AVERAGE_SIGNAL_BALANCE_EXPRESSIONS = {
    "average_saldo_20_minutes_100zl": "p.average_saldo_20_minutes",
    "average_saldo_60_minutes_100zl": "p.average_saldo_60_minutes",
}


def _signal_sign_count_expressions(balance_expression: str) -> list[str]:
    """Buduje dwa wyrażenia SQL liczące sygnały dodatnie i ujemne.

    Zera i NULL nie spełniają żadnego warunku, więc nie trafiają do wyniku.
    Zliczanie po ``s.id`` chroni przed podwojeniem sygnału, który ma kilka
    transakcji.

    :param balance_expression: Kolumna salda, np. ``p.average_saldo_20_minutes``.
    :return: Lista [liczba dodatnich, liczba ujemnych].
    """
    return [
        f"COUNT(DISTINCT CASE WHEN {balance_expression} > 0 THEN s.id END)",
        f"COUNT(DISTINCT CASE WHEN {balance_expression} < 0 THEN s.id END)",
    ]


def _transaction_report_expression(
    column_name: str, definition: dict[str, Any]
) -> str:
    """Buduje wyrażenie raportu, zachowując wzór wartości dla 100 zł.

    :param column_name: Klucz kolumny raportu.
    :param definition: Konfiguracja kolumny.
    :return: Wyrażenie SQL używane do pobrania, filtrowania i agregacji.
    """
    balance_expression = {
        "average_saldo_20_minutes_100zl": "p.average_saldo_20_minutes",
        "average_saldo_60_minutes_100zl": "p.average_saldo_60_minutes",
    }.get(column_name)
    if balance_expression is None:
        return definition["expression"]

    return (
        f"TRUNCATE("
        f"{SignalPotentialCalculator.DEPOSIT_PLN} * "
        f"{SignalPotentialCalculator.LEVERAGE} * "
        f"{balance_expression} / NULLIF(s.price, 0), 5)"
    )


algorithm_directory = Path(__file__).resolve().parent / "algorithm"
if not algorithm_directory.is_dir():
    algorithm_directory = (
        Path(__file__).resolve().parents[2]
        / "algorithms"
        / "Chat-gpt6"
        / "EURUSD"
    )
sys.path.insert(0, str(algorithm_directory))
grok_algorithm_directory = Path(__file__).resolve().parent / "grok_algorithm"
if not grok_algorithm_directory.is_dir():
    grok_algorithm_directory = (
        Path(__file__).resolve().parents[2]
        / "algorithms"
        / "Grok-45"
        / "EURUSD"
    )
sys.path.insert(0, str(grok_algorithm_directory))
dax_algorithm_directory = (
    Path(__file__).resolve().parent / "dax_algorithm"
)
if not dax_algorithm_directory.is_dir():
    dax_algorithm_directory = (
        Path(__file__).resolve().parents[2]
        / "algorithms"
        / "Claude-sonnet55"
        / "DAX40"
    )
dax_package_name = "claude_sonnet55_dax40"
dax_package_spec = importlib.util.spec_from_file_location(
    dax_package_name,
    dax_algorithm_directory / "__init__.py",
    submodule_search_locations=[str(dax_algorithm_directory)],
)
if dax_package_spec is None or dax_package_spec.loader is None:
    raise ImportError("Nie można załadować pakietu strategii DAX40.")
dax_package = importlib.util.module_from_spec(dax_package_spec)
sys.modules[dax_package_name] = dax_package
dax_package_spec.loader.exec_module(dax_package)

chat_dax_algorithm_directory = Path(__file__).resolve().parent / "chat_dax_algorithm"
if not chat_dax_algorithm_directory.is_dir():
    chat_dax_algorithm_directory = (
        Path(__file__).resolve().parents[2]
        / "algorithms"
        / "Chat-gpt6"
        / "DAX40"
    )
chat_dax_package_name = "chat_gpt6_dax40"
chat_dax_package_spec = importlib.util.spec_from_file_location(
    chat_dax_package_name,
    chat_dax_algorithm_directory / "__init__.py",
    submodule_search_locations=[str(chat_dax_algorithm_directory)],
)
if chat_dax_package_spec is None or chat_dax_package_spec.loader is None:
    raise ImportError("Nie można załadować pakietu strategii Chat-gpt6 DAX40.")
chat_dax_package = importlib.util.module_from_spec(chat_dax_package_spec)
sys.modules[chat_dax_package_name] = chat_dax_package
chat_dax_package_spec.loader.exec_module(chat_dax_package)

usdmxn_algorithm_directory = Path(__file__).resolve().parent / "usdmxn_algorithm"
if not usdmxn_algorithm_directory.is_dir():
    usdmxn_algorithm_directory = (
        Path(__file__).resolve().parents[2]
        / "algorithms"
        / "Chat-gpt6"
        / "USDMXN"
    )
usdmxn_package_name = "chat_gpt6_usdmxn"
usdmxn_package_spec = importlib.util.spec_from_file_location(
    usdmxn_package_name,
    usdmxn_algorithm_directory / "__init__.py",
    submodule_search_locations=[str(usdmxn_algorithm_directory)],
)
if usdmxn_package_spec is None or usdmxn_package_spec.loader is None:
    raise ImportError("Nie można załadować pakietu strategii USDMXN.")
usdmxn_package = importlib.util.module_from_spec(usdmxn_package_spec)
sys.modules[usdmxn_package_name] = usdmxn_package
usdmxn_package_spec.loader.exec_module(usdmxn_package)

usdjpy_algorithm_directory = Path(__file__).resolve().parent / "usdjpy_algorithm"
if not usdjpy_algorithm_directory.is_dir():
    usdjpy_algorithm_directory = (
        Path(__file__).resolve().parents[2]
        / "algorithms"
        / "Chat-gpt6"
        / "USDJPY"
    )
usdjpy_package_name = "chat_gpt6_usdjpy"
usdjpy_package_spec = importlib.util.spec_from_file_location(
    usdjpy_package_name,
    usdjpy_algorithm_directory / "__init__.py",
    submodule_search_locations=[str(usdjpy_algorithm_directory)],
)
if usdjpy_package_spec is None or usdjpy_package_spec.loader is None:
    raise ImportError("Nie można załadować pakietu strategii USDJPY.")
usdjpy_package = importlib.util.module_from_spec(usdjpy_package_spec)
sys.modules[usdjpy_package_name] = usdjpy_package
usdjpy_package_spec.loader.exec_module(usdjpy_package)

grok45_usdmxn_algorithm_directory = (
    Path(__file__).resolve().parent / "grok_usdmxn_algorithm"
)
if not grok45_usdmxn_algorithm_directory.is_dir():
    grok45_usdmxn_algorithm_directory = (
        Path(__file__).resolve().parents[2]
        / "algorithms"
        / "Grok-45"
        / "USDMXN"
    )
grok45_usdmxn_package_name = "grok45_usdmxn"
grok45_usdmxn_package_spec = importlib.util.spec_from_file_location(
    grok45_usdmxn_package_name,
    grok45_usdmxn_algorithm_directory / "__init__.py",
    submodule_search_locations=[str(grok45_usdmxn_algorithm_directory)],
)
if grok45_usdmxn_package_spec is None or grok45_usdmxn_package_spec.loader is None:
    raise ImportError("Nie można załadować strategii Grok-45 USD/MXN.")
grok45_usdmxn_package = importlib.util.module_from_spec(
    grok45_usdmxn_package_spec
)
sys.modules[grok45_usdmxn_package_name] = grok45_usdmxn_package
grok45_usdmxn_package_spec.loader.exec_module(grok45_usdmxn_package)

btcusd_algorithm_directory = Path(__file__).resolve().parent / "btc_algorithm"
if not btcusd_algorithm_directory.is_dir():
    btcusd_algorithm_directory = (
        Path(__file__).resolve().parents[2]
        / "algorithms"
        / "Grok-45"
        / "BTCUSD"
    )
btcusd_package_name = "grok45_btcusd"
btcusd_package_spec = importlib.util.spec_from_file_location(
    btcusd_package_name,
    btcusd_algorithm_directory / "__init__.py",
    submodule_search_locations=[str(btcusd_algorithm_directory)],
)
if btcusd_package_spec is None or btcusd_package_spec.loader is None:
    raise ImportError("Nie można załadować strategii Grok-45 BTC/USD.")
btcusd_package = importlib.util.module_from_spec(btcusd_package_spec)
sys.modules[btcusd_package_name] = btcusd_package
btcusd_package_spec.loader.exec_module(btcusd_package)

chat_btcusd_algorithm_directory = Path(__file__).resolve().parent / "chat_btc_algorithm"
if not chat_btcusd_algorithm_directory.is_dir():
    chat_btcusd_algorithm_directory = (
        Path(__file__).resolve().parents[2]
        / "algorithms"
        / "Chat-gpt6"
        / "BTCUSD"
    )
chat_btcusd_package_name = "chat_gpt6_btcusd"
chat_btcusd_package_spec = importlib.util.spec_from_file_location(
    chat_btcusd_package_name,
    chat_btcusd_algorithm_directory / "__init__.py",
    submodule_search_locations=[str(chat_btcusd_algorithm_directory)],
)
if (
    chat_btcusd_package_spec is None
    or chat_btcusd_package_spec.loader is None
):
    raise ImportError("Nie można załadować strategii Chat-gpt6 BTC/USD.")
chat_btcusd_package = importlib.util.module_from_spec(
    chat_btcusd_package_spec
)
sys.modules[chat_btcusd_package_name] = chat_btcusd_package
chat_btcusd_package_spec.loader.exec_module(chat_btcusd_package)

claude_btcusd_algorithm_directory = (
    Path(__file__).resolve().parent / "claude_btc_algorithm"
)
if not claude_btcusd_algorithm_directory.is_dir():
    claude_btcusd_algorithm_directory = (
        Path(__file__).resolve().parents[2]
        / "algorithms"
        / "Claude-sonnet55"
        / "BTCUSD"
    )
claude_btcusd_package_name = "claude_sonnet55_btcusd"
claude_btcusd_package_spec = importlib.util.spec_from_file_location(
    claude_btcusd_package_name,
    claude_btcusd_algorithm_directory / "__init__.py",
    submodule_search_locations=[str(claude_btcusd_algorithm_directory)],
)
if (
    claude_btcusd_package_spec is None
    or claude_btcusd_package_spec.loader is None
):
    raise ImportError("Nie można załadować strategii Claude-sonnet55 BTC/USD.")
claude_btcusd_package = importlib.util.module_from_spec(
    claude_btcusd_package_spec
)
sys.modules[claude_btcusd_package_name] = claude_btcusd_package
claude_btcusd_package_spec.loader.exec_module(claude_btcusd_package)

claude_eurusd_algorithm_directory = (
    Path(__file__).resolve().parent / "claude_eurusd_algorithm"
)
if not claude_eurusd_algorithm_directory.is_dir():
    claude_eurusd_algorithm_directory = (
        Path(__file__).resolve().parents[2]
        / "algorithms"
        / "Claude-sonnet55"
        / "EURUSD"
    )
claude_eurusd_package_name = "claude_sonnet55_eurusd"
claude_eurusd_package_spec = importlib.util.spec_from_file_location(
    claude_eurusd_package_name,
    claude_eurusd_algorithm_directory / "__init__.py",
    submodule_search_locations=[str(claude_eurusd_algorithm_directory)],
)
if (
    claude_eurusd_package_spec is None
    or claude_eurusd_package_spec.loader is None
):
    raise ImportError("Nie można załadować strategii Claude EUR/USD.")
claude_eurusd_package = importlib.util.module_from_spec(
    claude_eurusd_package_spec
)
sys.modules[claude_eurusd_package_name] = claude_eurusd_package
claude_eurusd_package_spec.loader.exec_module(claude_eurusd_package)

human_algorithm_directory = Path(__file__).resolve().parent / "human_algorithm"
if not human_algorithm_directory.is_dir():
    human_algorithm_directory = (
        Path(__file__).resolve().parents[2] / "algorithms" / "human"
    )
human_package_name = "human_reference_algorithms"
human_package_spec = importlib.util.spec_from_file_location(
    human_package_name,
    human_algorithm_directory / "__init__.py",
    submodule_search_locations=[str(human_algorithm_directory)],
)
if human_package_spec is None or human_package_spec.loader is None:
    raise ImportError("Nie można załadować algorytmów wzorcowych human.")
human_package = importlib.util.module_from_spec(human_package_spec)
sys.modules[human_package_name] = human_package
human_package_spec.loader.exec_module(human_package)

from EURUSDStrategyV1 import EURUSDStrategyV1, STRATEGY_NAME  # noqa: E402
from EURUSDStrategyV2 import (  # noqa: E402
    Candle as Grok45Candle,
    EURUSDStrategyV2,
    STRATEGY_NAME as GROK45_V2_STRATEGY_NAME,
)
GROK45_CPP_STRATEGY_NAME = "Grok-45/EURUSDC++StrategyV1"
from market_products import (  # noqa: E402
    get_monitored_symbols,
    get_open_symbols,
    get_stale_candle_threshold_minutes,
    is_ibkr_product,
    is_market_open,
    is_monitored_product,
)
from prompt_templates import (  # noqa: E402
    ALGORITHM_PROMPT_SEEDS,
    INITIAL_SIGNAL_REVIEW_PROMPT,
    PROMPT_TEMPLATE_VERSION,
)
from ai_verification import (  # noqa: E402
    AIVerificationError,
    AIVerificationWorker,
    load_verifier_routing_config,
)
from prompt_versioning import (  # noqa: E402
    NO_PROMPT_VERSION_FILTER_VALUE,
    PromptVersion,
    VersionBump,
)
from verification_prompt_store import VerificationPromptStore  # noqa: E402
from sound_alert import play_alert  # noqa: E402
from market_data import Candle  # noqa: E402
from signal_potential_calculator import (  # noqa: E402
    LEGACY_CANDLE_SOURCE_MAX_SIGNAL_ID,
    SINGLE_CANDLE_BALANCE_COLUMNS,
    SignalPotentialCalculator,
)
from signal_serializer import Signal  # noqa: E402
from transaction_tracker import TransactionTracker  # noqa: E402
from transaction_catch_up import OpenTransactionCatchUp  # noqa: E402
from transaction_variant_service import TransactionVariantService  # noqa: E402
import transaction_variant_repository  # noqa: E402
from daily_sentences import (  # noqa: E402
    create_daily_sentences_table,
    fetch_daily_sentences,
)
from claude_sonnet55_dax40.DAX40StrategyV1 import (  # noqa: E402
    DAX40StrategyV1,
)
from claude_sonnet55_dax40.config import (  # noqa: E402
    BEEP_ENABLED as DAX40_BEEP_ENABLED,
)
from claude_sonnet55_dax40.storage import DAX40Storage  # noqa: E402
from chat_gpt6_dax40.DAX40StrategyV1 import (  # noqa: E402
    DAX40StrategyV1 as ChatDAX40Strategy,
)
from chat_gpt6_dax40.config import (  # noqa: E402
    BEEP_ENABLED as CHAT_DAX40_BEEP_ENABLED,
    HISTORY_LIMIT as CHAT_DAX40_HISTORY_LIMIT,
)
from chat_gpt6_dax40.storage import DAX40SignalStorage  # noqa: E402
from chat_gpt6_usdmxn.USDMXNStrategyV1 import (  # noqa: E402
    USDMXNStrategyV1,
)
from chat_gpt6_usdmxn.config import (  # noqa: E402
    BEEP_ENABLED as USDMXN_BEEP_ENABLED,
    DATABASE_SYMBOL as USDMXN_DATABASE_SYMBOL,
    HISTORY_LIMIT as USDMXN_HISTORY_LIMIT,
    STRATEGY_NAME as USDMXN_STRATEGY_NAME,
)
from chat_gpt6_usdmxn.storage import USDMXNSignalStorage  # noqa: E402
from chat_gpt6_usdjpy.USDJPYStrategyV1 import (  # noqa: E402
    USDJPYStrategyV1,
)
from chat_gpt6_usdjpy.config import (  # noqa: E402
    BEEP_ENABLED as USDJPY_BEEP_ENABLED,
    DATABASE_SYMBOL as USDJPY_DATABASE_SYMBOL,
    HISTORY_LIMIT as USDJPY_HISTORY_LIMIT,
    STRATEGY_NAME as USDJPY_STRATEGY_NAME,
)
from chat_gpt6_usdjpy.storage import USDJPYSignalStorage  # noqa: E402
from grok45_usdmxn.USDMXNStrategyV1 import (  # noqa: E402
    USDMXNStrategyV1 as Grok45USDMXNStrategy,
)
from grok45_usdmxn.config import (  # noqa: E402
    BEEP_ENABLED as GROK45_USDMXN_BEEP_ENABLED,
    HISTORY_LIMIT as GROK45_USDMXN_HISTORY_LIMIT,
    STRATEGY_NAME as GROK45_USDMXN_STRATEGY_NAME,
)
from grok45_usdmxn.storage import (  # noqa: E402
    USDMXNSignalStorage as Grok45USDMXNSignalStorage,
)
from grok45_btcusd.BTCUSDStrategyV1 import (  # noqa: E402
    BTCUSDStrategyV1,
)
from grok45_btcusd.config import (  # noqa: E402
    BEEP_ENABLED as BTCUSD_BEEP_ENABLED,
    COOLDOWN_SECONDS as BTCUSD_COOLDOWN_SECONDS,
    DATABASE_SYMBOL as BTCUSD_DATABASE_SYMBOL,
    HISTORY_LIMIT as BTCUSD_HISTORY_LIMIT,
    STRATEGY_NAME as BTCUSD_STRATEGY_NAME,
)
from grok45_btcusd.storage import BTCUSDSignalStorage  # noqa: E402
from chat_gpt6_btcusd.BTCUSDStrategyV1 import (  # noqa: E402
    BTCUSDStrategyV1 as ChatGPT6BTCUSDStrategy,
)
from chat_gpt6_btcusd.config import (  # noqa: E402
    BEEP_ENABLED as CHAT_GPT6_BTCUSD_BEEP_ENABLED,
    COOLDOWN_MINUTES as CHAT_GPT6_BTCUSD_COOLDOWN_MINUTES,
    DATABASE_SYMBOL as CHAT_GPT6_BTCUSD_DATABASE_SYMBOL,
    HISTORY_LIMIT as CHAT_GPT6_BTCUSD_HISTORY_LIMIT,
    STRATEGY_NAME as CHAT_GPT6_BTCUSD_STRATEGY_NAME,
)
from chat_gpt6_btcusd.storage import (  # noqa: E402
    BTCUSDSignalStorage as ChatGPT6BTCUSDSignalStorage,
)
from claude_sonnet55_btcusd.BTCUSDStrategyV1 import (  # noqa: E402
    BTCUSDStrategyV1 as ClaudeBTCUSDStrategy,
)
from claude_sonnet55_btcusd.config import (  # noqa: E402
    BEEP_ENABLED as CLAUDE_BTCUSD_BEEP_ENABLED,
    COOLDOWN_MINUTES as CLAUDE_BTCUSD_COOLDOWN_MINUTES,
    DB_SYMBOL as CLAUDE_BTCUSD_DATABASE_SYMBOL,
    HISTORY_LIMIT as CLAUDE_BTCUSD_HISTORY_LIMIT,
    STRATEGY_NAME as CLAUDE_BTCUSD_STRATEGY_NAME,
)
from claude_sonnet55_btcusd.storage import (  # noqa: E402
    BTCUSDStorage as ClaudeBTCUSDStorage,
)
from claude_sonnet55_eurusd import (  # noqa: E402
    BEEP_ENABLED as CLAUDE_EURUSD_BEEP_ENABLED,
    COOLDOWN_MINUTES as CLAUDE_EURUSD_COOLDOWN_MINUTES,
    EURUSDStrategyV1 as ClaudeEURUSDStrategy,
    HISTORY_LIMIT as CLAUDE_EURUSD_HISTORY_LIMIT,
    STRATEGY_NAME as CLAUDE_EURUSD_STRATEGY_NAME,
)

WARSAW_TIME_ZONE = ZoneInfo("Europe/Warsaw")
MAX_BACKFILL_CANDLES = 1000
GROK45_ANALYSIS_WINDOW = 100
SP500_PROCESS_TIMEOUT_SECONDS = 30
CANDLE_STRATEGY_POLL_INTERVAL_SECONDS = 1
logger = logging.getLogger(__name__)

CANDLE_COMPARISON_SOURCES = {
    # Pierwsza pozycja otwiera się domyślnie w widoku „Zestawienie świec”.
    "ctrader": build_ctrader_comparison_source(),
    "twelve_data": {
        "name": "Twelve Data",
        "table": "candles",
        "has_bid_ask": False,
        # Brak metadanych potwierdzających zgodność jednostek wolumenu.
        "volume_comparable": False,
    },
}


def _format_api_timestamp(timestamp: datetime) -> str:
    """Formatuje czas API do 19-znakowej postaci wymaganej przez klienta C++.

    Args:
        timestamp: Data i czas, które mają zostać zwrócone klientowi.

    Returns:
        Tekst w formacie ``YYYY-MM-DD HH:MM:SS``.
    """
    return timestamp.strftime("%Y-%m-%d %H:%M:%S")


def _candle_comparison_join_clause(source: dict[str, object]) -> str:
    """Tworzy warunek łączenia świec po symbolu i dokładnym czasie UTC.

    Args:
        source: Wpis katalogu porównań. Opcjonalne ``symbol_expression`` tłumaczy
            symbol IBKR na symbol źródła, ``row_filter`` zawęża jego świece, a
            ``same_time_convention`` oznacza, że źródło zapisuje czas tak jak
            IBKR i świece można łączyć wprost po indeksie (dużo szybciej).

    Returns:
        Fragment SQL ``INNER JOIN``.
    """
    symbol_expression = source.get("symbol_expression", "ibkr.symbol")
    row_filter = source.get("row_filter")
    extra_condition = f"AND {row_filter}" if row_filter else ""
    join_start = f"""
        INNER JOIN `{source["table"]}` AS comparison
            ON comparison.symbol = {symbol_expression}
            {extra_condition}"""
    if source.get("same_time_convention"):
        return f"""{join_start}
            AND comparison.datetime = ibkr.datetime
            AND comparison.utc_offset_minutes = ibkr.utc_offset_minutes
    """
    ibkr_utc = (
        "DATE_SUB(ibkr.datetime, "
        "INTERVAL ibkr.utc_offset_minutes MINUTE)"
    )
    comparison_utc = (
        "DATE_SUB(comparison.datetime, "
        "INTERVAL comparison.utc_offset_minutes MINUTE)"
    )
    return f"""{join_start}
            AND comparison.utc_offset_minutes BETWEEN -840 AND 840
            AND comparison.datetime BETWEEN
                DATE_SUB({ibkr_utc}, INTERVAL 14 HOUR)
                AND DATE_ADD({ibkr_utc}, INTERVAL 14 HOUR)
            AND {comparison_utc} = {ibkr_utc}
    """


def _format_candle_difference(
    ibkr_value: Decimal | int | str | None,
    comparison_value: Decimal | int | str | None,
) -> str:
    """Zwraca dokładną różnicę IBKR minus drugie źródło albo pusty tekst.

    Args:
        ibkr_value: Wartość świecy IBKR.
        comparison_value: Wartość odpowiadającej świecy drugiego źródła.

    Returns:
        Różnica dziesiętna bez zaokrąglania albo pusty tekst, gdy brak wartości.
    """
    if ibkr_value is None or comparison_value is None:
        return ""
    with localcontext() as context:
        context.prec = 50
        difference = Decimal(ibkr_value) - Decimal(comparison_value)
    return format(difference, "f")


def _format_candle_spread_difference(
    ibkr_bid: Decimal | int | str | None,
    ibkr_ask: Decimal | int | str | None,
    comparison_bid: Decimal | int | str | None,
    comparison_ask: Decimal | int | str | None,
) -> str:
    """Porównuje spready Ask-Bid, nie zastępując brakujących kwotowań zerem.

    Args:
        ibkr_bid: Bid świecy IBKR.
        ibkr_ask: Ask świecy IBKR.
        comparison_bid: Bid świecy drugiego źródła.
        comparison_ask: Ask świecy drugiego źródła.

    Returns:
        Różnica spreadów albo pusty tekst, jeśli brakuje któregoś kwotowania.
    """
    if any(
        value is None
        for value in (ibkr_bid, ibkr_ask, comparison_bid, comparison_ask)
    ):
        return ""
    with localcontext() as context:
        context.prec = 50
        ibkr_spread = Decimal(ibkr_ask) - Decimal(ibkr_bid)
        comparison_spread = (
            Decimal(comparison_ask) - Decimal(comparison_bid)
        )
        difference = ibkr_spread - comparison_spread
    return format(difference, "f")


def _format_warsaw_timestamp_from_unix(
    timestamp: Decimal | float | int | None,
) -> str:
    """Zamienia czas epoki na polski format API albo pusty tekst dla NULL.

    Args:
        timestamp: Czas Unix odczytany dla `insert_date`.

    Returns:
        Czas w strefie Europe/Warsaw albo pusty tekst, jeśli wartość jest NULL.

    Raises:
        OverflowError, OSError, ValueError: Gdy czas nie mieści się w zakresie dat.
    """
    if timestamp is None:
        return ""
    utc_timestamp = datetime.fromtimestamp(float(timestamp), timezone.utc)
    warsaw_timestamp = utc_timestamp.astimezone(WARSAW_TIME_ZONE)
    return _format_api_timestamp(warsaw_timestamp.replace(tzinfo=None))


class SP500StrategyError(RuntimeError):
    """Sygnalizuje błąd procesu strategii po zapisaniu świecy w bazie."""


class XAUUSDStrategyError(RuntimeError):
    """Sygnalizuje błąd analizy XAUUSD po zapisaniu świecy."""


class ClaudeUSDJPYStrategyError(RuntimeError):
    """Sygnalizuje błąd procesu strategii Claude USD/JPY."""


def _saved_xauusd_signal(
    completed: subprocess.CompletedProcess[str],
    strategy_name: str,
    candle_open_time: datetime,
) -> tuple[str, bool] | None:
    """Odczytuje kierunek zapisanego sygnału albo informuje o braku nowego wpisu.

    Kod 3 oznacza, że strategia nie utworzyła nowego rekordu. Kody 0 i 4
    oznaczają zapis; kod 4 może wystąpić, gdy dźwięk strategii jest wyłączony.

    Returns:
        Para (kierunek, czy dźwięk jest dozwolony) lub None dla duplikatu.

    Raises:
        XAUUSDStrategyError: Gdy proces lub jego wynik nie potwierdza poprawnego zapisu.
    """
    if completed.returncode == 3:
        logger.debug(
            "Strategia %s nie utworzyła nowego wpisu dla świecy %s (kod 3).",
            strategy_name,
            candle_open_time.isoformat(),
        )
        return None
    if completed.returncode not in {0, 4}:
        logger.error(
            "Strategia %s zakończyła się błędem %s: %s",
            strategy_name,
            completed.returncode,
            completed.stderr.strip(),
        )
        raise XAUUSDStrategyError(
            f"Strategia {strategy_name} zakończyła się błędem."
        )
    try:
        result = json.loads(completed.stdout)
    except (json.JSONDecodeError, TypeError) as error:
        logger.error(
            "Strategia %s zwróciła niepoprawny JSON dla świecy %s: %s",
            strategy_name,
            candle_open_time.isoformat(),
            completed.stderr.strip(),
        )
        raise XAUUSDStrategyError(
            f"Strategia {strategy_name} zwróciła niepoprawny wynik."
        ) from error
    signal = result.get("signal") if isinstance(result, dict) else None
    if not isinstance(signal, str) or signal.upper() not in {
        "LONG",
        "SHORT",
        "NONE",
    }:
        logger.error(
            "Strategia %s nie zwróciła poprawnego kierunku dla świecy %s.",
            strategy_name,
            candle_open_time.isoformat(),
        )
        raise XAUUSDStrategyError(
            f"Strategia {strategy_name} nie zwróciła poprawnego sygnału."
        )
    return signal.upper(), completed.returncode == 0


def _run_xauusd_strategy(
    candle_open_time: datetime,
) -> tuple[str, bool] | None:
    """Uruchamia strategię Chat-gpt6 XAU/USD dla świecy UTC.

    Returns:
        Para (kierunek, czy dźwięk jest dozwolony) lub None dla duplikatu.

    Raises:
        XAUUSDStrategyError: Gdy nie można uruchomić procesu albo wynik jest błędny.
    """
    algorithm_directory = Path(__file__).resolve().parent / "xauusd_algorithm"
    if not algorithm_directory.is_dir():
        algorithm_directory = (
            Path(__file__).resolve().parents[2] / "algorithms" / "Chat-gpt6" / "XAUUSD"
        )
    command = [
        sys.executable, str(algorithm_directory / "XAUUSDStrategyV1.py"),
        "--api-candle-open-epoch", str(int(candle_open_time.timestamp())),
    ]
    try:
        completed = subprocess.run(
            command, capture_output=True, text=True,
            timeout=SP500_PROCESS_TIMEOUT_SECONDS, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise XAUUSDStrategyError("Nie udało się uruchomić strategii XAUUSD.") from error
    return _saved_xauusd_signal(
        completed, "Chat-gpt6/XAUUSDStrategyV1", candle_open_time
    )


def _run_claude_xauusd_strategy(
    candle_open_time: datetime,
) -> tuple[str, bool] | None:
    """Uruchamia strategię Claude XAU/USD dla świecy UTC.

    Returns:
        Para (kierunek, czy dźwięk jest dozwolony) lub None dla duplikatu.

    Raises:
        XAUUSDStrategyError: Gdy nie można uruchomić procesu albo wynik jest błędny.
    """
    algorithm_directory = (
        Path(__file__).resolve().parent / "claude_xauusd_algorithm"
    )
    if not algorithm_directory.is_dir():
        algorithm_directory = (
            Path(__file__).resolve().parents[2]
            / "algorithms"
            / "Claude-sonnet55"
            / "XAUUSD"
        )
    command = [
        sys.executable,
        str(algorithm_directory / "XAUUSDStrategyV1.py"),
        "--api-candle-open-epoch",
        str(int(candle_open_time.timestamp())),
    ]
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=SP500_PROCESS_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise XAUUSDStrategyError(
            "Nie udało się uruchomić strategii Claude XAU/USD."
        ) from error
    return _saved_xauusd_signal(
        completed, "Claude-sonnet55/XAUUSDStrategyV1", candle_open_time
    )


def _run_claude_usdjpy_strategy(
    candle_open_time: datetime,
) -> tuple[str, bool] | None:
    """Uruchamia Claude USD/JPY dla zamkniętej świecy przez tryb API.

    Returns:
        Para (kierunek, czy dźwięk jest dozwolony) lub None dla duplikatu.

    Raises:
        ClaudeUSDJPYStrategyError: Gdy proces nie może zapisać albo zwraca błędny wynik.
    """
    algorithm_directory = (
        Path(__file__).resolve().parent / "claude_usdjpy_algorithm"
    )
    if not algorithm_directory.is_dir():
        algorithm_directory = (
            Path(__file__).resolve().parents[2]
            / "algorithms"
            / "Claude-sonnet55"
            / "USDJPY"
        )
    command = [
        sys.executable,
        str(algorithm_directory / "USDJPYStrategyV1.py"),
        "--api-candle-open-epoch",
        str(int(candle_open_time.timestamp())),
    ]
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=SP500_PROCESS_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ClaudeUSDJPYStrategyError(
            "Nie udało się uruchomić strategii Claude USD/JPY."
        ) from error

    if completed.returncode == 3:
        logger.debug(
            "Claude USD/JPY nie utworzyła nowego wpisu dla świecy %s.",
            candle_open_time.isoformat(),
        )
        return None
    if completed.returncode not in {0, 4}:
        logger.error(
            "Strategia Claude USD/JPY zakończyła się błędem %s: %s",
            completed.returncode,
            completed.stderr.strip(),
        )
        raise ClaudeUSDJPYStrategyError(
            "Strategia Claude USD/JPY zakończyła się błędem."
        )
    try:
        result = json.loads(completed.stdout)
    except (json.JSONDecodeError, TypeError) as error:
        logger.error(
            "Strategia Claude USD/JPY zwróciła błędny JSON dla świecy %s.",
            candle_open_time.isoformat(),
        )
        raise ClaudeUSDJPYStrategyError(
            "Strategia Claude USD/JPY zwróciła niepoprawny wynik."
        ) from error

    signal = result.get("signal") if isinstance(result, dict) else None
    if not isinstance(signal, str) or signal.upper() not in {
        "LONG",
        "SHORT",
        "NONE",
    }:
        logger.error(
            "Strategia Claude USD/JPY nie zwróciła poprawnego sygnału dla %s.",
            candle_open_time.isoformat(),
        )
        raise ClaudeUSDJPYStrategyError(
            "Strategia Claude USD/JPY nie zwróciła poprawnego sygnału."
        )
    return signal.upper(), completed.returncode == 0


def _run_claude_usdjpy_batch(
    candle_open_times: list[datetime],
) -> list[dict[str, object]]:
    """Uruchamia raz strategię Claude dla wszystkich zamkniętych świec paczki.

    Returns:
        Wyniki pojedynczych ewaluacji; błędy świec są logowane i oznaczane w wynikach.

    Raises:
        ClaudeUSDJPYStrategyError: Gdy proces lub jego zbiorczy wynik jest nieprawidłowy.
    """
    algorithm_directory = (
        Path(__file__).resolve().parent / "claude_usdjpy_algorithm"
    )
    if not algorithm_directory.is_dir():
        algorithm_directory = (
            Path(__file__).resolve().parents[2]
            / "algorithms"
            / "Claude-sonnet55"
            / "USDJPY"
        )
    command = [
        sys.executable,
        str(algorithm_directory / "USDJPYStrategyV1.py"),
        "--api-candle-open-epochs",
        *(
            str(int(candle_open_time.timestamp()))
            for candle_open_time in candle_open_times
        ),
    ]
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=SP500_PROCESS_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ClaudeUSDJPYStrategyError(
            "Nie udało się uruchomić strategii Claude USD/JPY dla paczki."
        ) from error

    if completed.returncode not in {0, 3, 4, 5}:
        logger.error(
            "Strategia Claude USD/JPY dla paczki zakończyła się błędem %s: %s",
            completed.returncode,
            completed.stderr.strip(),
        )
        raise ClaudeUSDJPYStrategyError(
            "Strategia Claude USD/JPY nie przetworzyła paczki."
        )
    try:
        payload = json.loads(completed.stdout)
    except (json.JSONDecodeError, TypeError) as error:
        raise ClaudeUSDJPYStrategyError(
            "Strategia Claude USD/JPY zwróciła niepoprawny wynik paczki."
        ) from error
    results = payload.get("results") if isinstance(payload, dict) else None
    if not isinstance(results, list) or len(results) != len(candle_open_times):
        raise ClaudeUSDJPYStrategyError(
            "Strategia Claude USD/JPY zwróciła niepełny wynik paczki."
        )

    expected_epochs = [
        int(candle_open_time.timestamp()) for candle_open_time in candle_open_times
    ]
    for expected_epoch, result in zip(expected_epochs, results):
        if not isinstance(result, dict):
            raise ClaudeUSDJPYStrategyError(
                "Wynik świecy Claude USD/JPY ma nieprawidłowy format."
            )
        if result.get("candle_open_epoch") != expected_epoch:
            raise ClaudeUSDJPYStrategyError(
                "Wynik Claude USD/JPY nie odpowiada kolejności świec paczki."
            )
        if result.get("error"):
            logger.error(
                "Strategia Claude USD/JPY pominęła świecę %s z błędem.",
                datetime.fromtimestamp(expected_epoch, timezone.utc).isoformat(),
            )
            continue
        signal = result.get("signal")
        if (
            not isinstance(signal, str)
            or signal not in {"LONG", "SHORT", "NONE"}
            or not isinstance(result.get("saved"), bool)
        ):
            raise ClaudeUSDJPYStrategyError(
                "Wynik Claude USD/JPY nie zawiera poprawnego sygnału."
            )
    return results


def _run_sp500_process(candle_open_time: datetime, container_directory: str,
                       author: str) -> bool:
    """Uruchamia strategię autora dla świecy UTC; błąd procesu zgłasza SP500StrategyError."""
    algorithm_directory = Path(__file__).resolve().parent / container_directory
    if not algorithm_directory.is_dir():
        algorithm_directory = (
            Path(__file__).resolve().parents[2]
            / "algorithms"
            / author
            / "S&P500"
        )
    command = [
        sys.executable,
        str(algorithm_directory / "S&P500StrategyV1.py"),
        "--api-candle-open-epoch",
        str(int(candle_open_time.timestamp())),
    ]
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=SP500_PROCESS_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise SP500StrategyError(
            f"Nie udało się uruchomić strategii S&P 500 ({author})."
        ) from error
    if completed.returncode == 0:
        return True
    if completed.returncode in (3, 4):
        return False
    logger.error(
        "Strategia S&P 500 (%s) zakończyła się błędem %s: %s",
        author,
        completed.returncode,
        completed.stderr.strip(),
    )
    raise SP500StrategyError(f"Strategia S&P 500 ({author}) zakończyła się błędem.")


def _run_sp500_strategy(candle_open_time: datetime) -> bool:
    """Uruchamia strategię Claude dla otwarcia UTC i zwraca żądanie dźwięku."""
    return _run_sp500_process(candle_open_time, "sp500_algorithm", "Claude-sonnet55")


class GrokSP500Worker:
    """Nadzoruje osobny proces pętli Grok S&P500."""

    def __init__(self) -> None:
        """Przygotowuje blokady i wątek; nie uruchamia procesu."""
        self._stop = Event()
        self._lock = Lock()
        self._process = None
        self._thread = Thread(target=self._run, daemon=True, name="grok-sp500")

    def start(self) -> None:
        """Uruchamia wątek nadzorujący; błędy uruchomienia wątku są propagowane."""
        self._thread.start()

    def _run(self) -> None:
        """Uruchamia proces i ponawia go po awarii."""
        directory = Path(__file__).resolve().parent / "grok_sp500_algorithm"
        if not directory.is_dir():
            directory = Path(__file__).resolve().parents[2] / "algorithms" / "Grok-45" / "S&P500"
        command = [sys.executable, "-u", str(directory / "S&P500StrategyV1.py"), "--loop"]
        while not self._stop.is_set():
            try:
                with self._lock:
                    if self._stop.is_set():
                        return
                    self._process = subprocess.Popen(
                        command, stdout=subprocess.DEVNULL
                    )
                    process = self._process
                process.wait()
                if not self._stop.is_set():
                    logger.error("Pętla Grok S&P500 zakończyła się kodem %s.", process.returncode)
            except OSError:
                logger.exception("Nie można uruchomić pętli Grok S&P500.")
            finally:
                with self._lock:
                    self._process = None
            self._stop.wait(5)

    def stop(self) -> None:
        """Kończy własny proces i czeka na wątek; nie dotyka innych procesów."""
        self._stop.set()
        with self._lock:
            process = self._process
            if process is not None and process.poll() is None:
                try:
                    process.terminate()
                except ProcessLookupError:
                    pass
        if process is not None:
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
                process.wait()
        self._thread.join(timeout=10)


class CandleRecord(BaseModel):
    """Opis jednej świecy rynkowej przesyłanej przez aplikację desktopową."""

    model_config = ConfigDict(extra="forbid")

    symbol: str = Field(min_length=1, max_length=32, pattern=r"^[A-Z0-9./_-]+$")
    datetime: datetime
    open: Decimal = Field(gt=Decimal("0"), max_digits=20, decimal_places=10)
    high: Decimal = Field(gt=Decimal("0"), max_digits=20, decimal_places=10)
    low: Decimal = Field(gt=Decimal("0"), max_digits=20, decimal_places=10)
    close: Decimal = Field(gt=Decimal("0"), max_digits=20, decimal_places=10)
    volume: Decimal | None = Field(
        default=None, ge=Decimal("0"), max_digits=30, decimal_places=10
    )

    @field_validator("datetime")
    @classmethod
    def require_timezone(cls, candle_datetime: datetime) -> datetime:
        """Wymaga strefy czasowej, aby zapisywać czas świecy jednoznacznie w UTC."""
        if candle_datetime.tzinfo is None or candle_datetime.utcoffset() is None:
            raise ValueError("datetime musi zawierać strefę czasową.")
        if candle_datetime.second != 0 or candle_datetime.microsecond != 0:
            raise ValueError("datetime świecy M1 musi zaczynać się równo w pełnej minucie.")
        return candle_datetime

    @model_validator(mode="after")
    def validate_ohlc_range(self) -> "CandleRecord":
        """Sprawdza, czy zakres świecy zawiera ceny otwarcia i zamknięcia."""
        if (
            self.high < self.open
            or self.high < self.close
            or self.low > self.open
            or self.low > self.close
            or self.low > self.high
        ):
            raise ValueError("Wartości OHLC nie tworzą prawidłowego zakresu świecy.")
        return self


class IBKRCandleRecord(CandleRecord):
    """Opis świecy IBKR z opcjonalnymi kwotowaniami bid i ask."""

    bid: Decimal | None = Field(
        default=None, gt=Decimal("0"), max_digits=20, decimal_places=10
    )
    ask: Decimal | None = Field(
        default=None, gt=Decimal("0"), max_digits=20, decimal_places=10
    )

    @model_validator(mode="after")
    def validate_bid_ask_range(self) -> "IBKRCandleRecord":
        """Sprawdza kolejność kwotowań bid/ask.

        Returns:
            Ten sam rekord po poprawnej walidacji.

        Raises:
            ValueError: Gdy cena bid jest wyższa od ceny ask.
        """
        if self.bid is not None and self.ask is not None and self.bid > self.ask:
            raise ValueError("Cena bid nie może być wyższa od ceny ask.")
        return self


class CandleBatch(BaseModel):
    """Opis paczki świec zapisywanych podczas uzupełniania historii."""

    candles: list[CandleRecord] = Field(min_length=1, max_length=MAX_BACKFILL_CANDLES)


class IBKRCandleBatch(BaseModel):
    """Opis paczki świec IBKR do zapisu oraz ewaluacji strategii."""

    candles: list[IBKRCandleRecord] = Field(
        min_length=1, max_length=MAX_BACKFILL_CANDLES
    )


class Grok45SignalRecord(BaseModel):
    """Opis sygnału LONG/SHORT wygenerowanego przez algorytm Grok-45."""

    model_config = ConfigDict(extra="forbid")

    instrument: Literal["EUR/USD"]
    price: Decimal = Field(gt=Decimal("0"), max_digits=20, decimal_places=10)
    timestamp: int = Field(gt=0)
    signal: Literal["LONG", "SHORT"]
    parameters: dict[str, int | float | str | None]

    @field_validator("price", mode="before")
    @classmethod
    def fit_price_to_database_precision(cls, value: object) -> object:
        """Zaokrągla cenę sygnału do precyzji DECIMAL zapisanej w bazie."""
        try:
            return Decimal(str(value)).quantize(
                Decimal("0.0000000001"), rounding=ROUND_HALF_UP
            )
        except InvalidOperation:
            return value


def _grok45_candles_from_history(candles: list[Candle]) -> list[Grok45Candle]:
    """Przekształca ostatnie zamknięte świece API na format Grok V2."""
    current_minute = datetime.now(timezone.utc).replace(
        second=0, microsecond=0
    )
    closed_candles = [
        candle
        for candle in candles
        if candle.timestamp.astimezone(timezone.utc) < current_minute
    ]
    return [
        Grok45Candle(
            timestamp=int(candle.timestamp.timestamp()),
            open=candle.open,
            high=candle.high,
            low=candle.low,
            close=candle.close,
            volume=candle.volume or 0.0,
        )
        for candle in closed_candles[-GROK45_ANALYSIS_WINDOW:]
    ]


def _generate_grok45_v2_signal(
    candles: list[Grok45Candle],
) -> Grok45SignalRecord | None:
    """Zamienia wynik Grok V2 na rekord bazy, jeśli spełniono warunki sygnału."""
    response = json.loads(EURUSDStrategyV2().generate(candles))
    if response["signal"] not in ("LONG", "SHORT"):
        return None
    return Grok45SignalRecord.model_validate(response)


_LATEST_AI_DECISIONS_SQL = """
    SELECT current_decision.*
    FROM ai_decisions AS current_decision
    JOIN (
        SELECT transaction_id, MAX(`version`) AS latest_version
        FROM ai_decisions
        GROUP BY transaction_id
    ) AS latest
        ON latest.transaction_id = current_decision.transaction_id
        AND latest.latest_version = current_decision.`version`
"""

_SIGNAL_AI_DECISION_OPTIONS = frozenset(
    {"waiting", "any_yes", "any_no", "all_yes", "all_no"}
)


def _build_signal_ai_decision_filter(
    selected_decisions: list[str],
    configured_verifiers: list[tuple[str, str]],
) -> tuple[str | None, list[str]]:
    """Buduje predykat SQL dla filtrów zbiorczych i decyzji per weryfikator.

    Args:
        selected_decisions: Zaznaczone wartości filtra Decyzja AI.
        configured_verifiers: Skonfigurowane identyfikatory i nazwy weryfikatorów.

    Returns:
        Predykat SQL albo None oraz wartości do bezpiecznego parametryzowania.

    Raises:
        ValueError: Gdy filtr zawiera nieznaną opcję lub weryfikator.
    """
    if any(not isinstance(value, str) for value in selected_decisions):
        raise ValueError("Filtr decyzji AI zawiera nieznaną opcję.")

    provider_labels = dict(configured_verifiers)
    known_provider_ids = set(provider_labels)
    provider_options = {
        f"verifier_{decision}:{provider_id}"
        for provider_id in known_provider_ids
        for decision in ("accept", "decline")
    }
    selected = set(selected_decisions)
    if not selected.issubset(
        _SIGNAL_AI_DECISION_OPTIONS | provider_options
    ):
        raise ValueError("Filtr decyzji AI zawiera nieznaną opcję.")
    if not selected:
        return None, []

    conditions: list[str] = []
    query_values: list[str] = []
    if "waiting" in selected:
        conditions.append(
            "(verification_job.status IS NULL "
            "OR verification_job.status <> 'completed')"
        )
    if "any_yes" in selected:
        conditions.append(
            "JSON_SEARCH(ai_verifier_summary.decisions, "
            "'one', 'TAK') IS NOT NULL"
        )
    if "any_no" in selected:
        conditions.append(
            "JSON_SEARCH(ai_verifier_summary.decisions, "
            "'one', 'NIE') IS NOT NULL"
        )
    if "all_yes" in selected:
        conditions.append(
            "JSON_LENGTH(ai_verifier_summary.decisions) > 0 "
            "AND JSON_SEARCH(ai_verifier_summary.decisions, "
            "'one', 'TAK') IS NOT NULL "
            "AND JSON_SEARCH(ai_verifier_summary.decisions, "
            "'one', 'NIE') IS NULL "
            "AND JSON_SEARCH(ai_verifier_summary.decisions, "
            "'one', 'OCZEKUJE') IS NULL"
        )
    if "all_no" in selected:
        conditions.append(
            "JSON_LENGTH(ai_verifier_summary.decisions) > 0 "
            "AND JSON_SEARCH(ai_verifier_summary.decisions, "
            "'one', 'NIE') IS NOT NULL "
            "AND JSON_SEARCH(ai_verifier_summary.decisions, "
            "'one', 'TAK') IS NULL "
            "AND JSON_SEARCH(ai_verifier_summary.decisions, "
            "'one', 'OCZEKUJE') IS NULL"
        )

    provider_exists = f"""
        EXISTS (
            SELECT 1
            FROM transactions AS selected_transaction
            JOIN ({_LATEST_AI_DECISIONS_SQL}) AS selected_decision
                ON selected_decision.transaction_id = selected_transaction.id
            WHERE selected_transaction.signal_id = s.id
                AND (
                    COALESCE(
                        selected_decision.provider_id,
                        selected_transaction.verifier_id
                    ) = %s
                    OR (
                        selected_decision.provider_id IS NULL
                        AND selected_transaction.verifier_id = 'legacy'
                        AND selected_decision.ai_name = %s
                    )
                )
                AND selected_decision.ai_decision = %s
        )
    """
    provider_accept_conditions: list[str] = []
    for provider_id in sorted(known_provider_ids):
        if f"verifier_accept:{provider_id}" in selected:
            provider_accept_conditions.append(provider_exists)
            query_values.extend(
                (provider_id, provider_labels[provider_id], "accept")
            )
    conditions.extend(provider_accept_conditions)

    provider_decline_conditions: list[str] = []
    for provider_id in sorted(known_provider_ids):
        if f"verifier_decline:{provider_id}" in selected:
            provider_decline_conditions.append(
                f"({provider_exists} AND NOT {provider_exists})"
            )
            query_values.extend(
                (
                    provider_id,
                    provider_labels[provider_id],
                    "decline",
                    provider_id,
                    provider_labels[provider_id],
                    "accept",
                )
            )
    if provider_decline_conditions:
        # Kilka opcji NIE łączy się zwykłym OR: każdy wskazany weryfikator
        # musi odrzucić sygnał, a brak jego decyzji nie spełnia warunku.
        conditions.append(
            "(" + " AND ".join(provider_decline_conditions) + ")"
        )

    no_verification_condition = """
        EXISTS (
            SELECT 1
            FROM algorithms AS signal_algorithm
            WHERE signal_algorithm.name = s.algorithm_name
                AND signal_algorithm.ai_verification_enabled = FALSE
        )
    """
    decision_condition = "(" + " OR ".join(conditions) + ")"
    return (
        f"({no_verification_condition} OR {decision_condition})",
        query_values,
    )


class MarketDataRepository:
    """Zarządza produktami i pobranymi świecami."""

    def __init__(self) -> None:
        """Pobiera ustawienia połączenia z bazy ze zmiennych środowiskowych."""
        self.database_settings = {
            "host": os.environ["MYSQL_HOST"],
            "port": int(os.environ.get("MYSQL_PORT", "3306")),
            "user": os.environ["MYSQL_USER"],
            "password": os.environ["MYSQL_PASSWORD"],
            "database": os.environ["MYSQL_DATABASE"],
            "charset": "utf8mb4",
        }
        self.signal_potential_calculator = SignalPotentialCalculator()

    def initialize(self) -> None:
        """Tworzy tabele, jeśli nie istnieją; błędy połączenia przerywają start API."""
        connection = mysql.connector.connect(**self.database_settings)
        try:
            cursor = connection.cursor()
            try:
                cursor.execute(
                    """
                    CREATE TABLE IF NOT EXISTS products (
                        symbol VARCHAR(32) PRIMARY KEY,
                        created_at TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)
                    ) ENGINE=InnoDB
                    """
                )
                TodoRepository.initialize_schema(cursor)
                create_daily_sentences_table(cursor)

                cursor.execute(
                    """
                    CREATE TABLE IF NOT EXISTS prompts (
                        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
                        prompt LONGTEXT NOT NULL,
                        used_context BOOLEAN NOT NULL DEFAULT FALSE,
                        used_parameters BOOLEAN NOT NULL DEFAULT FALSE,
                        prompt_in_use BOOLEAN NOT NULL DEFAULT FALSE,
                        used_candles BOOLEAN NOT NULL DEFAULT FALSE,
                        prompt_template_version SMALLINT UNSIGNED NOT NULL DEFAULT 0
                    ) ENGINE=InnoDB
                    DEFAULT CHARACTER SET utf8mb4
                    COLLATE utf8mb4_unicode_ci
                    """
                )
                self._migrate_prompt_used_candles(cursor)
                self._migrate_prompt_template_version(cursor)
                self._migrate_prompt_encoding(cursor)
                cursor.execute(
                    """
                    INSERT IGNORE INTO prompts
                        (id, prompt, used_context, used_parameters, prompt_in_use,
                         used_candles)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    """,
                    (1, INITIAL_SIGNAL_REVIEW_PROMPT, True, True, True, True),
                )
                self._migrate_prompt_template(cursor)
                self._initialize_algorithm_prompts(cursor)
                self._migrate_algorithms(cursor)
                self._initialize_prompt_version_tables(cursor)
                VerificationPromptStore.initialize_schema(
                    cursor,
                    tuple(
                        provider_id
                        for provider_id, _label in
                        self.configured_verifier_providers()
                    ),
                )
                cursor.execute("DROP TABLE IF EXISTS price_history")
                cursor.execute(
                    """
                    CREATE TABLE IF NOT EXISTS candles (
                        symbol VARCHAR(32) NOT NULL,
                        datetime DATETIME(6) NOT NULL,
                        open DECIMAL(20, 10) NOT NULL,
                        high DECIMAL(20, 10) NOT NULL,
                        low DECIMAL(20, 10) NOT NULL,
                        close DECIMAL(20, 10) NOT NULL,
                        volume DECIMAL(30, 10) NULL,
                        utc_offset_minutes SMALLINT NOT NULL DEFAULT 32767,
                        insert_date TIMESTAMP(6) NULL
                            DEFAULT CURRENT_TIMESTAMP(6),
                        PRIMARY KEY (symbol, datetime, utc_offset_minutes),
                        CONSTRAINT fk_candles_product
                            FOREIGN KEY (symbol) REFERENCES products(symbol)
                    ) ENGINE=InnoDB
                    """
                )
                cursor.execute(
                    """
                    CREATE TABLE IF NOT EXISTS candles_IBKR (
                        symbol VARCHAR(32) NOT NULL,
                        datetime DATETIME(6) NOT NULL,
                        open DECIMAL(20, 10) NOT NULL,
                        high DECIMAL(20, 10) NOT NULL,
                        low DECIMAL(20, 10) NOT NULL,
                        close DECIMAL(20, 10) NOT NULL,
                        volume DECIMAL(30, 10) NULL,
                        bid DECIMAL(20, 10) NULL,
                        ask DECIMAL(20, 10) NULL,
                        utc_offset_minutes SMALLINT NOT NULL DEFAULT 32767,
                        insert_date TIMESTAMP(6) NULL
                            DEFAULT CURRENT_TIMESTAMP(6),
                        PRIMARY KEY (symbol, datetime, utc_offset_minutes),
                        CONSTRAINT fk_candles_ibkr_product
                            FOREIGN KEY (symbol) REFERENCES products(symbol)
                    ) ENGINE=InnoDB
                    """
                )
                initialize_ctrader_schema(cursor)
                cursor.execute(
                    """
                    CREATE TABLE IF NOT EXISTS candle_gaps (
                        symbol VARCHAR(32) NOT NULL,
                        candle_datetime_utc DATETIME(6) NOT NULL,
                        status ENUM('missing', 'filled') NOT NULL DEFAULT 'missing',
                        detected_at_utc DATETIME(6) NOT NULL,
                        filled_at_utc DATETIME(6) NULL,
                        PRIMARY KEY (symbol, candle_datetime_utc),
                        INDEX idx_candle_gaps_status_time
                            (status, candle_datetime_utc),
                        CONSTRAINT fk_candle_gaps_product
                            FOREIGN KEY (symbol) REFERENCES products(symbol)
                    ) ENGINE=InnoDB
                    """
                )
                cursor.execute(
                    """
                    CREATE TABLE IF NOT EXISTS signals (
                        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
                        `datetime` DATETIME(6) NOT NULL,
                        product VARCHAR(32) NOT NULL,
                        price DECIMAL(20, 10) NOT NULL,
                        `signal` ENUM('short', 'long', 'none') NOT NULL,
                        algorithm_name VARCHAR(255) NOT NULL,
                        ai_decision JSON NULL,
                        transaction_id BIGINT UNSIGNED NULL,
                        candles_count INT UNSIGNED NOT NULL,
                        signal_parameters JSON NOT NULL,
                        source_timestamp BIGINT NULL,
                        INDEX idx_signals_product_datetime (product, `datetime`),
                        INDEX idx_signals_algorithm_datetime (algorithm_name, `datetime`),
                        UNIQUE KEY uq_signals_source_timestamp
                            (product, algorithm_name, source_timestamp, `signal`),
                        CONSTRAINT fk_signals_product
                            FOREIGN KEY (product) REFERENCES products(symbol)
                    ) ENGINE=InnoDB
                    """
                )
                self._migrate_signal_enum(cursor)
                self._migrate_signal_source_timestamp(cursor)
                self._initialize_ai_verification_schema(cursor)
                initialize_real_trading_schema(cursor)
                self._initialize_candle_strategy_batch_schema(cursor)
                cursor.execute(
                    """
                    CREATE TABLE IF NOT EXISTS algorithm_evaluations (
                        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
                        product VARCHAR(32) NOT NULL,
                        algorithm_name VARCHAR(255) NOT NULL,
                        source_timestamp BIGINT NOT NULL,
                        `signal` ENUM('short', 'long', 'none') NOT NULL,
                        notification_pending BOOLEAN NOT NULL DEFAULT FALSE,
                        created_at_utc DATETIME(6) NOT NULL
                            DEFAULT CURRENT_TIMESTAMP(6),
                        UNIQUE KEY uq_algorithm_evaluations_source_timestamp
                            (product, algorithm_name, source_timestamp),
                        INDEX idx_algorithm_evaluations_pending
                            (notification_pending, id),
                        CONSTRAINT fk_algorithm_evaluations_product
                            FOREIGN KEY (product) REFERENCES products(symbol)
                    ) ENGINE=InnoDB
                    """
                )
                single_candle_columns = ",\n".join(
                    f"`{column_name}` DECIMAL(20, 5) NULL DEFAULT NULL"
                    for column_name in SINGLE_CANDLE_BALANCE_COLUMNS
                )
                cursor.execute(
                    f"""
                    CREATE TABLE IF NOT EXISTS signal_potention (
                        id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
                        signal_id BIGINT UNSIGNED NOT NULL,
                        {single_candle_columns},
                        saldo_10aggr_candles DECIMAL(20, 5) NULL DEFAULT NULL,
                        saldo_20_aggr_candles DECIMAL(20, 5) NULL DEFAULT NULL,
                        average_saldo_20_minutes
                            DECIMAL(20, 5) NULL DEFAULT NULL,
                        best_candle_20_minute INT NULL DEFAULT NULL,
                        `100zl_deal_20` DECIMAL(20, 5) NULL DEFAULT NULL,
                        best_candle_60_minute INT NULL DEFAULT NULL,
                        saldo_60_aggr_candles DECIMAL(20, 5) NULL DEFAULT NULL,
                        average_saldo_60_minutes
                            DECIMAL(20, 5) NULL DEFAULT NULL,
                        `100zl_deal_60` DECIMAL(20, 5) NULL DEFAULT NULL,
                        average_spread DECIMAL(20, 5) NOT NULL,
                        potential_calculated BOOLEAN NOT NULL DEFAULT FALSE,
                        UNIQUE KEY uq_signal_potention_signal_id (signal_id),
                        CONSTRAINT fk_signal_potention_signal
                            FOREIGN KEY (signal_id) REFERENCES signals(id)
                    ) ENGINE=InnoDB
                    """
                )
                self._migrate_signal_potention_schema(cursor)
                self._migrate_eurusd_symbol(cursor)
                self._migrate_algorithm_names(cursor)
                self._migrate_candle_timestamps(cursor)
                self._migrate_candle_insert_date(cursor)
                self._migrate_signal_candle_source(cursor)
                create_signal_candle_view(cursor, ctrader_environment())
                # Każdy broker liczony osobno - świece nigdy się nie mieszają.
                for source in CandleSource:
                    self._sync_signal_potention_spreads(cursor, source)
                    self.signal_potential_calculator.update_pending(
                        cursor, source=source
                    )
                connection.commit()
            finally:
                cursor.close()
        finally:
            connection.close()

    @staticmethod
    def _migrate_eurusd_symbol(cursor: mysql.connector.cursor.MySQLCursor) -> None:
        """Przenosi dane EURUSD/USD do symbolu EUR/USD bez nadpisywania rekordow."""
        old_symbol = "EURUSD/USD"
        new_symbol = "EUR/USD"
        duplicate_queries = (
            (
                "candles",
                """SELECT COUNT(*) FROM candles old JOIN candles new
                   ON old.datetime = new.datetime
                   AND old.utc_offset_minutes = new.utc_offset_minutes
                   WHERE old.symbol = %s AND new.symbol = %s""",
            ),
            (
                "candle_gaps",
                """SELECT COUNT(*) FROM candle_gaps old JOIN candle_gaps new
                   ON old.candle_datetime_utc = new.candle_datetime_utc
                   WHERE old.symbol = %s AND new.symbol = %s""",
            ),
            (
                "signals",
                """SELECT COUNT(*) FROM signals old JOIN signals new
                   ON old.algorithm_name = new.algorithm_name
                   AND old.source_timestamp = new.source_timestamp
                   AND old.`signal` = new.`signal`
                   WHERE old.product = %s AND new.product = %s
                   AND old.source_timestamp IS NOT NULL""",
            ),
            (
                "algorithm_evaluations",
                """SELECT COUNT(*) FROM algorithm_evaluations old
                   JOIN algorithm_evaluations new
                   ON old.algorithm_name = new.algorithm_name
                   AND old.source_timestamp = new.source_timestamp
                   WHERE old.product = %s AND new.product = %s""",
            ),
        )
        for table_name, query in duplicate_queries:
            cursor.execute(query, (old_symbol, new_symbol))
            if int(cursor.fetchone()[0]) > 0:
                raise RuntimeError(
                    f"Nie mozna scalic symboli EUR/USD: tabela {table_name} "
                    "zawiera nakladajace sie rekordy."
                )

        cursor.execute(
            "INSERT IGNORE INTO products (symbol) "
            "SELECT %s FROM products WHERE symbol = %s",
            (new_symbol, old_symbol),
        )
        for table_name, column_name in (
            ("candles", "symbol"),
            ("candle_gaps", "symbol"),
            ("signals", "product"),
            ("algorithm_evaluations", "product"),
        ):
            cursor.execute(
                f"UPDATE `{table_name}` SET `{column_name}` = %s "
                f"WHERE `{column_name}` = %s",
                (new_symbol, old_symbol),
            )
        cursor.execute(
            "UPDATE signals SET signal_parameters = "
            "JSON_SET(signal_parameters, '$.instrument', %s) "
            "WHERE JSON_UNQUOTE(JSON_EXTRACT(signal_parameters, '$.instrument')) = %s",
            (new_symbol, old_symbol),
        )
        cursor.execute("DELETE FROM products WHERE symbol = %s", (old_symbol,))

    @staticmethod
    def _migrate_algorithm_names(
        cursor: mysql.connector.cursor.MySQLCursor,
    ) -> None:
        """Normalizuje historyczne nazwy strategii bez utraty rekordow."""
        name_mappings = (
            ("Grok-45", "Grok-45/EURUSDC++StrategyV1"),
            ("Grok-45/EURUSD/EURUSDStrategyV2", "Grok-45/EURUSDStrategyV2"),
            ("Grok-45/USDMXN/USDMXNStrategyV1", "Grok-45/USDMXNStrategyV1"),
            ("Chat-gpt6/EURUSD/EURUSDStrategyV1", "Chat-gpt6/EURUSDStrategyV1"),
            ("Chat-gpt6/DAX40/DAX40StrategyV1", "Chat-gpt6/DAX40StrategyV1"),
            ("Chat-gpt6/USDMXN/USDMXNStrategyV1", "Chat-gpt6/USDMXNStrategyV1"),
            ("Chat-gpt6/USDJPY/USDJPYStrategyV1", "Chat-gpt6/USDJPYStrategyV1"),
            ("Claude-sonnet55/BTCUSD", "Claude-sonnet55/BTCUSDStrategyV1"),
            ("Claude-sonnet55/EURUSD/MicroTransactions", "Claude-sonnet55/EURUSDStrategyV1"),
            ("Claude-sonnet55/MicroTransactions", "Claude-sonnet55/EURUSDStrategyV1"),
        )
        for old_name, new_name in name_mappings:
            cursor.execute(
                "SELECT 1 FROM algorithms WHERE name = %s LIMIT 1",
                (new_name,),
            )
            if cursor.fetchone() is not None:
                cursor.execute(
                    "DELETE FROM algorithms WHERE name = %s", (old_name,)
                )
            else:
                cursor.execute(
                    "UPDATE algorithms SET name = %s WHERE name = %s",
                    (new_name, old_name),
                )
            for table_name in ("signals", "algorithm_evaluations"):
                if table_name == "signals":
                    collision_query = """SELECT COUNT(*) FROM signals old
                        JOIN signals new ON old.product = new.product
                        AND old.source_timestamp = new.source_timestamp
                        AND old.`signal` = new.`signal`
                        AND old.source_timestamp IS NOT NULL
                        WHERE old.algorithm_name = %s
                        AND new.algorithm_name = %s"""
                else:
                    collision_query = """SELECT COUNT(*) FROM algorithm_evaluations old
                        JOIN algorithm_evaluations new
                        ON old.product = new.product
                        AND old.source_timestamp = new.source_timestamp
                        WHERE old.algorithm_name = %s
                        AND new.algorithm_name = %s"""
                cursor.execute(collision_query, (old_name, new_name))
                if int(cursor.fetchone()[0]) > 0:
                    raise RuntimeError(
                        f"Nie mozna zmienic nazwy algorytmu {old_name!r}: "
                        f"tabela {table_name} zawiera nakladajace sie rekordy "
                        f"dla {new_name!r}."
                    )
                cursor.execute(
                    f"UPDATE `{table_name}` SET algorithm_name = %s "
                    "WHERE algorithm_name = %s",
                    (new_name, old_name),
                )

    def _migrate_prompt_used_candles(
        self, cursor: mysql.connector.cursor.MySQLCursor
    ) -> None:
        """Dodaje flagę użycia świec i ustawia ją dla istniejącego promptu startowego."""
        cursor.execute(
            "SHOW COLUMNS FROM prompts LIKE %s",
            ("used_candles",),
        )
        if cursor.fetchone() is None:
            cursor.execute(
                """
                ALTER TABLE prompts
                ADD COLUMN used_candles BOOLEAN NOT NULL DEFAULT FALSE
                """
            )
            cursor.execute(
                "UPDATE prompts SET used_candles = TRUE WHERE id = %s",
                (1,),
            )

    @staticmethod
    def _initialize_algorithm_prompts(
        cursor: mysql.connector.cursor.MySQLCursor,
    ) -> None:
        """Tworzy tabelę promptów algorytmów i dodaje brakujące wpisy startowe.

        Args:
            cursor: Kursor aktywnego połączenia z bazą MySQL.

        Returns:
            None.

        Raises:
            mysql.connector.Error: Gdy utworzenie tabeli lub zapis promptów się nie uda.
        """
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS algorithm_prompts (
                id INT UNSIGNED NOT NULL PRIMARY KEY,
                prompt LONGTEXT NOT NULL
            ) ENGINE=InnoDB
            DEFAULT CHARACTER SET utf8mb4
            COLLATE utf8mb4_unicode_ci
            """
        )
        for prompt_id, prompt_text in ALGORITHM_PROMPT_SEEDS:
            cursor.execute(
                """
                INSERT IGNORE INTO algorithm_prompts (id, prompt)
                VALUES (%s, %s)
                """,
                (prompt_id, prompt_text),
            )

    def _migrate_algorithms(
        self, cursor: mysql.connector.cursor.MySQLCursor
    ) -> None:
        """Tworzy rejestr algorytmów i przypisuje istniejącym promptom ich wpisy.

        Args:
            cursor: Kursor aktywnego połączenia z bazą MySQL.

        Returns:
            None.

        Raises:
            RuntimeError: Gdy brakuje wymaganego promptu o ID 1, 2 lub 3.
            mysql.connector.Error: Gdy migracja schematu lub zapis danych się nie uda.
        """
        required_prompt_ids = {1, 2, 3}
        cursor.execute(
            """
            SELECT id
            FROM algorithm_prompts
            WHERE id IN (%s, %s, %s)
            """,
            tuple(sorted(required_prompt_ids)),
        )
        existing_prompt_ids = {int(row[0]) for row in cursor.fetchall()}
        missing_prompt_ids = required_prompt_ids - existing_prompt_ids
        if missing_prompt_ids:
            missing_ids = ", ".join(
                str(prompt_id) for prompt_id in sorted(missing_prompt_ids)
            )
            raise RuntimeError(
                "Nie można zarejestrować algorytmów: brakuje promptów "
                f"algorithm_prompts.id: {missing_ids}."
            )

        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS algorithms (
                id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
                name VARCHAR(255) NOT NULL,
                provider VARCHAR(100) NOT NULL,
                instrument VARCHAR(32) NULL,
                `type` ENUM('AI', 'HUMAN') NOT NULL,
                ai_verification_enabled BOOLEAN NOT NULL DEFAULT TRUE,
                prompt_id INT UNSIGNED NOT NULL,
                verification_prompt_id BIGINT UNSIGNED NULL DEFAULT NULL,
                created_at TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
                UNIQUE KEY uq_algorithms_name (name),
                INDEX idx_algorithms_prompt_id (prompt_id),
                INDEX idx_algorithms_verification_prompt_id
                    (verification_prompt_id),
                CONSTRAINT fk_algorithms_prompt_id
                    FOREIGN KEY (prompt_id)
                    REFERENCES algorithm_prompts(id)
                    ON UPDATE RESTRICT
                    ON DELETE RESTRICT,
                CONSTRAINT fk_algorithms_verification_prompt_id
                    FOREIGN KEY (verification_prompt_id)
                    REFERENCES prompts(id)
                    ON UPDATE RESTRICT
                    ON DELETE RESTRICT
            ) ENGINE=InnoDB
            DEFAULT CHARACTER SET utf8mb4
            COLLATE utf8mb4_unicode_ci
            """
        )
        cursor.execute(
            "SHOW INDEX FROM algorithms WHERE Key_name = %s",
            ("uq_algorithms_name",),
        )
        name_index = cursor.fetchall()
        name_index_columns = tuple(
            row[4] for row in sorted(name_index, key=lambda row: row[3])
        )
        if name_index and (
            name_index_columns != ("name",)
            or any(int(row[1]) != 0 for row in name_index)
        ):
            cursor.execute("ALTER TABLE algorithms DROP INDEX uq_algorithms_name")
            name_index = []
        if not name_index:
            cursor.execute(
                "ALTER TABLE algorithms ADD UNIQUE KEY uq_algorithms_name (name)"
            )

        cursor.execute(
            """
            SELECT 1
            FROM information_schema.KEY_COLUMN_USAGE
            WHERE TABLE_SCHEMA = DATABASE()
                AND TABLE_NAME = %s
                AND COLUMN_NAME = %s
                AND REFERENCED_TABLE_NAME = %s
                AND REFERENCED_COLUMN_NAME = %s
            LIMIT 1
            """,
            ("algorithms", "prompt_id", "algorithm_prompts", "id"),
        )
        if cursor.fetchone() is None:
            cursor.execute(
                """
                ALTER TABLE algorithms
                ADD CONSTRAINT fk_algorithms_prompt_id
                FOREIGN KEY (prompt_id)
                REFERENCES algorithm_prompts(id)
                ON UPDATE RESTRICT
                ON DELETE RESTRICT
                """
            )

        self._migrate_algorithm_ai_verification_enabled(cursor)
        for algorithm_seed in ALGORITHM_REGISTRY_SEEDS:
            self.register_algorithm(cursor, *algorithm_seed)
        self._migrate_algorithm_verification_prompt_id(cursor)

    @staticmethod
    def _migrate_algorithm_ai_verification_enabled(
        cursor: mysql.connector.cursor.MySQLCursor,
    ) -> None:
        """Dodaje flagę weryfikacji AI i ustawia ją dla starszych rekordów.

        Args:
            cursor: Kursor aktywnego połączenia z bazą MySQL.

        Returns:
            None.

        Raises:
            mysql.connector.Error: Gdy sprawdzenie lub migracja kolumny się nie uda.
        """
        cursor.execute(
            "SHOW COLUMNS FROM algorithms LIKE %s",
            ("ai_verification_enabled",),
        )
        if cursor.fetchone() is not None:
            return
        cursor.execute(
            """
            ALTER TABLE algorithms
            ADD COLUMN ai_verification_enabled BOOLEAN NOT NULL DEFAULT TRUE
                AFTER `type`
            """
        )
        cursor.execute(
            """
            UPDATE algorithms
            SET ai_verification_enabled = (`type` <> 'HUMAN')
            """
        )

    @staticmethod
    def _migrate_algorithm_verification_prompt_id(
        cursor: mysql.connector.cursor.MySQLCursor,
    ) -> None:
        """Dodaje przypisanie promptu weryfikującego do każdego algorytmu."""
        cursor.execute(
            "SHOW COLUMNS FROM algorithms LIKE %s",
            ("verification_prompt_id",),
        )
        if cursor.fetchone() is None:
            cursor.execute(
                """
                ALTER TABLE algorithms
                ADD COLUMN verification_prompt_id BIGINT UNSIGNED NULL
                    DEFAULT NULL AFTER prompt_id
                """
            )
        cursor.execute(
            """
            SELECT id FROM prompts
            WHERE prompt_in_use = TRUE
            ORDER BY id
            LIMIT 2
            """
        )
        active_prompts = cursor.fetchall()
        if len(active_prompts) == 1:
            cursor.execute(
                """
                UPDATE algorithms
                SET verification_prompt_id = %s
                WHERE verification_prompt_id IS NULL
                """,
                (active_prompts[0][0],),
            )
        cursor.execute(
            """
            SELECT 1
            FROM information_schema.KEY_COLUMN_USAGE
            WHERE TABLE_SCHEMA = DATABASE()
                AND TABLE_NAME = 'algorithms'
                AND COLUMN_NAME = 'verification_prompt_id'
                AND REFERENCED_TABLE_NAME = 'prompts'
                AND REFERENCED_COLUMN_NAME = 'id'
            LIMIT 1
            """
        )
        if cursor.fetchone() is None:
            cursor.execute(
                """
                ALTER TABLE algorithms
                ADD CONSTRAINT fk_algorithms_verification_prompt_id
                    FOREIGN KEY (verification_prompt_id)
                    REFERENCES prompts(id)
                    ON UPDATE RESTRICT
                    ON DELETE RESTRICT
                """
            )

    @staticmethod
    def _initialize_prompt_version_tables(
        cursor: mysql.connector.cursor.MySQLCursor,
    ) -> None:
        """Tworzy historię wersji obu rodzajów promptów bez zmiany ich treści."""
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS verification_prompt_versions (
                id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
                prompt_id BIGINT UNSIGNED NOT NULL,
                version_number INT UNSIGNED NOT NULL,
                prompt LONGTEXT NOT NULL,
                created_at_utc DATETIME(6) NOT NULL
                    DEFAULT CURRENT_TIMESTAMP(6),
                UNIQUE KEY uq_verification_prompt_version
                    (prompt_id, version_number),
                CONSTRAINT fk_verification_prompt_versions_prompt
                    FOREIGN KEY (prompt_id) REFERENCES prompts(id)
                    ON DELETE RESTRICT
            ) ENGINE=InnoDB
            DEFAULT CHARACTER SET utf8mb4
            COLLATE utf8mb4_unicode_ci
            """
        )
        cursor.execute(
            """
            INSERT IGNORE INTO verification_prompt_versions
                (prompt_id, version_number, prompt)
            SELECT id, 1, prompt FROM prompts
            """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS algorithm_prompt_versions (
                id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
                prompt_id INT UNSIGNED NOT NULL,
                version_number INT UNSIGNED NOT NULL,
                prompt LONGTEXT NOT NULL,
                created_at_utc DATETIME(6) NOT NULL
                    DEFAULT CURRENT_TIMESTAMP(6),
                UNIQUE KEY uq_algorithm_prompt_version
                    (prompt_id, version_number),
                CONSTRAINT fk_algorithm_prompt_versions_prompt
                    FOREIGN KEY (prompt_id) REFERENCES algorithm_prompts(id)
                    ON DELETE RESTRICT
            ) ENGINE=InnoDB
            DEFAULT CHARACTER SET utf8mb4
            COLLATE utf8mb4_unicode_ci
            """
        )
        cursor.execute(
            """
            INSERT IGNORE INTO algorithm_prompt_versions
                (prompt_id, version_number, prompt)
            SELECT id, 1, prompt FROM algorithm_prompts
            """
        )

    @staticmethod
    def register_algorithm(
        cursor: mysql.connector.cursor.MySQLCursor,
        name: str,
        provider: str,
        instrument: str | None,
        algorithm_type: Literal["AI", "HUMAN"],
        prompt_id: int,
        ai_verification_enabled: bool | None = None,
    ) -> None:
        """Dodaje lub aktualizuje algorytm wraz z weryfikacją AI.

        Args:
            cursor: Kursor aktywnego połączenia z bazą MySQL.
            name: Unikalna nazwa implementacji algorytmu.
            provider: Model AI albo źródło algorytmu.
            instrument: Symbol instrumentu lub None dla strategii ogólnych.
            algorithm_type: Rodzaj algorytmu: AI albo HUMAN.
            prompt_id: Istniejące ID w tabeli algorithm_prompts.
            ai_verification_enabled: Czy sygnały algorytmu weryfikuje AI.
                Domyślnie True dla algorytmów AI i False dla HUMAN.

        Returns:
            None.

        Raises:
            ValueError: Gdy metadane wymagane do rejestracji są nieprawidłowe.
            mysql.connector.Error: Gdy zapis lub powiązanie promptu się nie uda.
        """
        if not name.strip() or not provider.strip():
            raise ValueError("Nazwa algorytmu i provider nie mogą być puste.")
        if algorithm_type not in {"AI", "HUMAN"}:
            raise ValueError("Typ algorytmu musi mieć wartość AI albo HUMAN.")
        if prompt_id < 1:
            raise ValueError("ID promptu musi być dodatnie.")
        if ai_verification_enabled is None:
            ai_verification_enabled = algorithm_type == "AI"
        elif not isinstance(ai_verification_enabled, bool):
            raise ValueError("Ustawienie weryfikacji AI musi być bool.")

        cursor.execute(
            """
            INSERT INTO algorithms
                (name, provider, instrument, `type`, prompt_id,
                 ai_verification_enabled)
            VALUES (%s, %s, %s, %s, %s, %s)
            AS new_algorithm
            ON DUPLICATE KEY UPDATE
                provider = new_algorithm.provider,
                instrument = new_algorithm.instrument,
                `type` = new_algorithm.`type`,
                prompt_id = new_algorithm.prompt_id,
                ai_verification_enabled =
                    new_algorithm.ai_verification_enabled
            """,
            (
                name,
                provider,
                instrument,
                algorithm_type,
                prompt_id,
                ai_verification_enabled,
            ),
        )

    @staticmethod
    def _ensure_prompt_seed_for_existing_ai_decisions(
        cursor: mysql.connector.cursor.MySQLCursor,
    ) -> None:
        """Sprawdza prompt startowy przed migracją istniejących decyzji.

        Args:
            cursor: Kursor aktywnego połączenia z bazą MySQL.

        Returns:
            None.

        Raises:
            RuntimeError: Gdy istnieją decyzje, ale brakuje prompts.id=1.
            mysql.connector.Error: Gdy sprawdzenie bazy danych się nie uda.
        """
        cursor.execute(
            """
            SELECT 1
            FROM information_schema.tables
            WHERE table_schema = DATABASE()
                AND table_name = %s
            """,
            ("ai_decisions",),
        )
        if cursor.fetchone() is None:
            return

        cursor.execute("SELECT 1 FROM ai_decisions LIMIT 1")
        if cursor.fetchone() is None:
            return

        cursor.execute("SELECT 1 FROM prompts WHERE id = %s", (1,))
        if cursor.fetchone() is not None:
            return

        message = (
            "Nie można przypisać istniejących decyzji AI do prompts.id=1, "
            "ponieważ ten prompt nie istnieje. Odtwórz właściwy rekord promptu "
            "przed uruchomieniem migracji."
        )
        logger.error(message)
        raise RuntimeError(message)

    def _migrate_prompt_template_version(
        self, cursor: mysql.connector.cursor.MySQLCursor
    ) -> None:
        """Dodaje znacznik wersji, który pozwala jednorazowo odświeżyć prompt startowy."""
        cursor.execute(
            "SHOW COLUMNS FROM prompts LIKE %s",
            ("prompt_template_version",),
        )
        if cursor.fetchone() is None:
            cursor.execute(
                """
                ALTER TABLE prompts
                ADD COLUMN prompt_template_version
                    SMALLINT UNSIGNED NOT NULL DEFAULT 0
                """
            )

    def _migrate_prompt_encoding(
        self, cursor: mysql.connector.cursor.MySQLCursor
    ) -> None:
        """Ustawia kodowanie utf8mb4 dla kolumny prompt w istniejącej tabeli."""
        cursor.execute(
            "SHOW FULL COLUMNS FROM prompts LIKE %s",
            ("prompt",),
        )
        prompt_column = cursor.fetchone()
        if prompt_column is None:
            raise RuntimeError("Nie znaleziono kolumny prompts.prompt.")

        collation = prompt_column[2]
        if not collation or not collation.startswith("utf8mb4_"):
            cursor.execute(
                """
                ALTER TABLE prompts
                MODIFY COLUMN prompt LONGTEXT
                    CHARACTER SET utf8mb4
                    COLLATE utf8mb4_unicode_ci
                    NOT NULL
                """
            )

    def _migrate_prompt_template(
        self, cursor: mysql.connector.cursor.MySQLCursor
    ) -> None:
        """Zastępuje przestarzały prompt startowy tylko raz dla danej wersji szablonu."""
        cursor.execute(
            """
            UPDATE prompts
            SET prompt = %s, prompt_template_version = %s
            WHERE id = %s AND prompt_template_version < %s
            """,
            (
                INITIAL_SIGNAL_REVIEW_PROMPT,
                PROMPT_TEMPLATE_VERSION,
                1,
                PROMPT_TEMPLATE_VERSION,
            ),
        )

    def _migrate_signal_source_timestamp(
        self, cursor: mysql.connector.cursor.MySQLCursor
    ) -> None:
        """Dodaje znacznik świecy i klucz blokujący duplikaty kierunków."""
        cursor.execute("SHOW COLUMNS FROM signals LIKE 'source_timestamp'")
        if cursor.fetchone() is None:
            cursor.execute(
                "ALTER TABLE signals ADD COLUMN source_timestamp BIGINT NULL"
            )
        cursor.execute(
            "SHOW INDEX FROM signals WHERE Key_name = %s",
            ("uq_signals_source_timestamp",),
        )
        existing_index = cursor.fetchall()
        existing_columns = tuple(
            row[4] for row in sorted(existing_index, key=lambda row: row[3])
        )
        required_columns = (
            "product",
            "algorithm_name",
            "source_timestamp",
            "signal",
        )
        if existing_index and existing_columns != required_columns:
            cursor.execute(
                "ALTER TABLE signals DROP INDEX uq_signals_source_timestamp"
            )
            existing_index = []
        if not existing_index:
            cursor.execute(
                """
                ALTER TABLE signals
                ADD UNIQUE KEY uq_signals_source_timestamp
                    (product, algorithm_name, source_timestamp, `signal`)
                """
            )

    @staticmethod
    def _initialize_candle_strategy_batch_schema(
        cursor: mysql.connector.cursor.MySQLCursor,
    ) -> None:
        """Tworzy kolejkę ocen paczek i odzyskuje porzucone zadania.

        Args:
            cursor: Kursor aktywnego połączenia z bazą MySQL.

        Returns:
            None.

        Raises:
            mysql.connector.Error: Gdy utworzenie kolejki w MySQL zawiedzie.
        """
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS candle_strategy_batch_jobs (
                id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
                batch_payload JSON NULL,
                status ENUM(
                    'pending', 'processing', 'completed', 'failed'
                ) NOT NULL DEFAULT 'pending',
                attempts INT UNSIGNED NOT NULL DEFAULT 0,
                last_error TEXT NULL,
                created_at_utc DATETIME(6) NOT NULL
                    DEFAULT CURRENT_TIMESTAMP(6),
                updated_at_utc DATETIME(6) NOT NULL
                    DEFAULT CURRENT_TIMESTAMP(6)
                    ON UPDATE CURRENT_TIMESTAMP(6),
                INDEX idx_candle_strategy_batch_status
                    (status, created_at_utc)
            ) ENGINE=InnoDB
            DEFAULT CHARACTER SET utf8mb4
            COLLATE utf8mb4_unicode_ci
            """
        )
        cursor.execute(
            """
            UPDATE candle_strategy_batch_jobs
            SET status = 'pending',
                last_error = CONCAT(
                    'Odzyskano zadanie po nieoczekiwanym zatrzymaniu API. ',
                    COALESCE(last_error, '')
                )
            WHERE status = 'processing'
                AND updated_at_utc <
                    UTC_TIMESTAMP(6) - INTERVAL 10 MINUTE
            """,
        )

    @staticmethod
    def _migrate_ai_decisions_prompt_id(
        cursor: mysql.connector.cursor.MySQLCursor,
    ) -> int:
        """Dodaje nullable klucz promptu bez zgadywania historii.

        Args:
            cursor: Kursor aktywnego połączenia z bazą MySQL.

        Returns:
            Zawsze zero; migracja celowo nie przypisuje nieznanych promptów.

        Raises:
            RuntimeError: Gdy istniejąca relacja ma niezgodny typ.
            mysql.connector.Error: Gdy migracja schematu w MySQL się nie uda.
        """
        cursor.execute(
            "SHOW COLUMNS FROM ai_decisions LIKE %s", ("prompt_id",)
        )
        prompt_column = cursor.fetchone()
        if prompt_column is None:
            cursor.execute(
                """
                ALTER TABLE ai_decisions
                ADD COLUMN prompt_id BIGINT UNSIGNED NULL
                    AFTER transaction_id
                """
            )
        else:
            actual_type = str(prompt_column[1]).lower()
            if actual_type != "bigint unsigned":
                raise RuntimeError(
                    "ai_decisions.prompt_id ma niezgodny typ; "
                    "oczekiwano BIGINT UNSIGNED."
                )

        cursor.execute(
            """
            SELECT
                kcu.CONSTRAINT_NAME,
                kcu.REFERENCED_TABLE_NAME,
                kcu.REFERENCED_COLUMN_NAME,
                rc.DELETE_RULE
            FROM information_schema.KEY_COLUMN_USAGE AS kcu
            JOIN information_schema.REFERENTIAL_CONSTRAINTS AS rc
                ON rc.CONSTRAINT_SCHEMA = kcu.CONSTRAINT_SCHEMA
                AND rc.CONSTRAINT_NAME = kcu.CONSTRAINT_NAME
                AND rc.TABLE_NAME = kcu.TABLE_NAME
            WHERE kcu.TABLE_SCHEMA = DATABASE()
                AND kcu.TABLE_NAME = 'ai_decisions'
                AND kcu.COLUMN_NAME = 'prompt_id'
                AND kcu.REFERENCED_TABLE_NAME IS NOT NULL
            """
        )
        prompt_foreign_keys = cursor.fetchall()
        if not prompt_foreign_keys:
            cursor.execute(
                """
                ALTER TABLE ai_decisions
                ADD CONSTRAINT fk_ai_decisions_prompt
                    FOREIGN KEY (prompt_id) REFERENCES prompts(id)
                    ON DELETE RESTRICT
                """
            )
        elif len(prompt_foreign_keys) != 1 or (
            str(prompt_foreign_keys[0][1]).lower() != "prompts"
            or str(prompt_foreign_keys[0][2]).lower() != "id"
            or str(prompt_foreign_keys[0][3]).upper()
                not in ("RESTRICT", "NO ACTION")
        ):
            raise RuntimeError(
                "ai_decisions.prompt_id ma niezgodny klucz obcy; "
                "oczekiwano prompts.id z usuwaniem RESTRICT."
            )

        return 0

    @staticmethod
    def _migrate_ai_decisions_prompt_version_id(
        cursor: mysql.connector.cursor.MySQLCursor,
    ) -> None:
        """Dodaje nullable relację do wersji promptu, nie imputując historii."""
        cursor.execute(
            "SHOW COLUMNS FROM ai_decisions LIKE %s",
            ("prompt_version_id",),
        )
        if cursor.fetchone() is None:
            cursor.execute(
                """
                ALTER TABLE ai_decisions
                ADD COLUMN prompt_version_id BIGINT UNSIGNED NULL
                    AFTER prompt_id,
                ADD INDEX idx_ai_decisions_prompt_version_id
                    (prompt_version_id),
                ADD CONSTRAINT fk_ai_decisions_prompt_version
                    FOREIGN KEY (prompt_version_id)
                    REFERENCES verification_prompt_versions(id)
                    ON DELETE RESTRICT
                """
            )
            return
        cursor.execute(
            """
            SELECT 1
            FROM information_schema.KEY_COLUMN_USAGE
            WHERE TABLE_SCHEMA = DATABASE()
                AND TABLE_NAME = 'ai_decisions'
                AND COLUMN_NAME = 'prompt_version_id'
                AND REFERENCED_TABLE_NAME = 'verification_prompt_versions'
                AND REFERENCED_COLUMN_NAME = 'id'
            LIMIT 1
            """
        )
        if cursor.fetchone() is None:
            cursor.execute(
                """
                ALTER TABLE ai_decisions
                ADD CONSTRAINT fk_ai_decisions_prompt_version
                    FOREIGN KEY (prompt_version_id)
                    REFERENCES verification_prompt_versions(id)
                    ON DELETE RESTRICT
                """
            )

    @staticmethod
    def _migrate_ai_verification_metadata(
        cursor: mysql.connector.cursor.MySQLCursor,
    ) -> None:
        """Dodaje metadane dostawcy bez uzupełniania nieznanych danych historycznych."""
        optional_columns = {
            "provider_id": (
                "VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NULL"
            ),
            "model_id": "VARCHAR(255) NULL",
            "verified_at_utc": "DATETIME(6) NULL",
        }
        for column_name, column_definition in optional_columns.items():
            cursor.execute(
                "SHOW COLUMNS FROM ai_decisions LIKE %s", (column_name,)
            )
            if cursor.fetchone() is None:
                cursor.execute(
                    f"ALTER TABLE ai_decisions ADD COLUMN {column_name} "
                    f"{column_definition}"
                )

        job_columns = {
            "assigned_provider_id": (
                "VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NULL"
            ),
            "last_error_type": "VARCHAR(64) NULL",
        }
        for column_name, column_definition in job_columns.items():
            cursor.execute(
                "SHOW COLUMNS FROM ai_verification_jobs LIKE %s",
                (column_name,),
            )
            if cursor.fetchone() is None:
                cursor.execute(
                    f"ALTER TABLE ai_verification_jobs ADD COLUMN "
                    f"{column_name} {column_definition}"
                )

    @staticmethod
    def _migrate_ai_verification_attempt_diagnostics(
        cursor: mysql.connector.cursor.MySQLCursor,
    ) -> None:
        """Dodaje do prób weryfikacji jednoznaczny status i kod HTTP.

        Migracja jest idempotentna i nie zmienia istniejących wierszy.
        """
        diagnostic_columns = {
            "verification_status": "VARCHAR(32) NULL",
            "http_status": "SMALLINT UNSIGNED NULL",
            "response_parsed": "TINYINT(1) NOT NULL DEFAULT 0",
            "decision_saved": "TINYINT(1) NOT NULL DEFAULT 0",
        }
        for column_name, column_definition in diagnostic_columns.items():
            cursor.execute(
                "SHOW COLUMNS FROM ai_verification_attempts LIKE %s",
                (column_name,),
            )
            if cursor.fetchone() is None:
                cursor.execute(
                    f"ALTER TABLE ai_verification_attempts ADD COLUMN "
                    f"{column_name} {column_definition}"
                )

    @staticmethod
    def _initialize_ai_verification_schema(
        cursor: mysql.connector.cursor.MySQLCursor,
    ) -> None:
        """Tworzy tabele weryfikacji i uruchamia kolejkę dla nowych sygnałów."""
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS `transactions` (
                id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
                signal_id BIGINT UNSIGNED NOT NULL,
                verifier_id VARCHAR(64)
                    CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
                `mode` ENUM('aggressive', 'moderate') NOT NULL,
                signal_status ENUM('long', 'short') NOT NULL,
                ai_decision_status ENUM('long', 'short') NOT NULL,
                open_price DECIMAL(20, 10) NOT NULL,
                stop_loss_price DECIMAL(20, 10) NOT NULL,
                take_profit_price DECIMAL(20, 10) NOT NULL,
                true_spread DECIMAL(20, 10) NOT NULL,
                time_to_open INT UNSIGNED NULL DEFAULT 0,
                time_from_open_to_close INT UNSIGNED NULL,
                transaction_status
                    ENUM('awaiting', 'in progress', 'closed', 'canceled')
                    NOT NULL DEFAULT 'awaiting',
                transaction_saldo DECIMAL(20, 10) NULL,
                transaction_100zl_deal DECIMAL(20, 5) NULL,
                signal_close_utc DATETIME(6) NOT NULL,
                calculation_start_utc DATETIME(6) NULL,
                opened_at_utc DATETIME(6) NULL,
                closed_at_utc DATETIME(6) NULL,
                UNIQUE KEY uq_transactions_signal_verifier_mode
                    (signal_id, verifier_id, `mode`),
                INDEX idx_transactions_status (transaction_status, signal_id),
                CONSTRAINT fk_transactions_signal
                    FOREIGN KEY (signal_id) REFERENCES signals(id)
                    ON DELETE CASCADE
            ) ENGINE=InnoDB
            """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS ai_decisions (
                id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
                transaction_id BIGINT UNSIGNED NOT NULL,
                prompt_id BIGINT UNSIGNED NULL,
                prompt_version_id BIGINT UNSIGNED NULL,
                provider_id VARCHAR(64)
                    CHARACTER SET ascii COLLATE ascii_bin NULL,
                model_id VARCHAR(255) NULL,
                verified_at_utc DATETIME(6) NULL,
                `version` SMALLINT UNSIGNED NOT NULL DEFAULT 1,
                ai_name VARCHAR(255) NOT NULL,
                ai_pts TINYINT UNSIGNED NOT NULL,
                ai_decision ENUM('accept', 'decline') NOT NULL,
                ai_decision_reason_msg VARCHAR(250) NOT NULL,
                ai_after_tramsaction_msg TEXT NULL,
                `mode` ENUM('aggressive', 'moderate') NOT NULL,
                UNIQUE KEY uq_ai_decisions_transaction_version
                    (transaction_id, `version`),
                INDEX idx_ai_decisions_prompt_version_id
                    (prompt_version_id),
                CONSTRAINT chk_ai_decisions_pts
                    CHECK (ai_pts BETWEEN 1 AND 100),
                CONSTRAINT fk_ai_decisions_prompt
                    FOREIGN KEY (prompt_id) REFERENCES prompts(id)
                    ON DELETE RESTRICT,
                CONSTRAINT fk_ai_decisions_transaction
                    FOREIGN KEY (transaction_id) REFERENCES `transactions`(id)
                    ON DELETE CASCADE
            ) ENGINE=InnoDB
                DEFAULT CHARACTER SET utf8mb4
                COLLATE utf8mb4_unicode_ci
                """
        )
        MarketDataRepository._migrate_ai_decisions_prompt_id(cursor)
        MarketDataRepository._migrate_ai_decisions_prompt_version_id(cursor)
        transaction_variant_repository.ensure_schema(cursor)
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS prompts_revision (
                id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
                full_prompt LONGTEXT NOT NULL,
                ai_decision_id BIGINT UNSIGNED NULL,
                ai_response LONGTEXT NOT NULL,
                created_at_utc DATETIME(6) NOT NULL
                    DEFAULT CURRENT_TIMESTAMP(6),
                INDEX idx_prompts_revision_decision (ai_decision_id),
                CONSTRAINT fk_prompts_revision_decision
                    FOREIGN KEY (ai_decision_id) REFERENCES ai_decisions(id)
                    ON DELETE SET NULL
            ) ENGINE=InnoDB
            DEFAULT CHARACTER SET utf8mb4
            COLLATE utf8mb4_unicode_ci
            """
        )
        MarketDataRepository._migrate_transactions_verifier_schema(cursor)
        cursor.execute(
            "SHOW COLUMNS FROM `transactions` LIKE 'calculation_start_utc'"
        )
        if cursor.fetchone() is None:
            cursor.execute(
                """
                ALTER TABLE `transactions`
                ADD COLUMN calculation_start_utc DATETIME(6) NULL
                    AFTER signal_close_utc
                """
            )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS ai_verification_jobs (
                id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
                signal_id BIGINT UNSIGNED NOT NULL,
                status ENUM(
                    'pending', 'processing', 'completed', 'failed', 'skipped'
                ) NOT NULL DEFAULT 'pending',
                last_error TEXT NULL,
                created_at_utc DATETIME(6) NOT NULL
                    DEFAULT CURRENT_TIMESTAMP(6),
                updated_at_utc DATETIME(6) NOT NULL
                    DEFAULT CURRENT_TIMESTAMP(6)
                    ON UPDATE CURRENT_TIMESTAMP(6),
                assigned_provider_id VARCHAR(64)
                    CHARACTER SET ascii COLLATE ascii_bin NULL,
                last_error_type VARCHAR(64) NULL,
                UNIQUE KEY uq_ai_verification_jobs_signal (signal_id),
                INDEX idx_ai_verification_jobs_status (status, created_at_utc),
                CONSTRAINT fk_ai_verification_jobs_signal
                    FOREIGN KEY (signal_id) REFERENCES signals(id)
                    ON DELETE CASCADE
            ) ENGINE=InnoDB
                DEFAULT CHARACTER SET utf8mb4
                COLLATE utf8mb4_unicode_ci
                """
        )
        MarketDataRepository._migrate_ai_verification_metadata(cursor)
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS ai_verification_rotation (
                rotation_id VARCHAR(64)
                    CHARACTER SET ascii COLLATE ascii_bin NOT NULL PRIMARY KEY,
                next_provider_index INT UNSIGNED NOT NULL DEFAULT 0,
                updated_at_utc DATETIME(6) NOT NULL
                    DEFAULT CURRENT_TIMESTAMP(6)
                    ON UPDATE CURRENT_TIMESTAMP(6)
            ) ENGINE=InnoDB
            """
        )
        cursor.execute(
            """
            INSERT IGNORE INTO ai_verification_rotation
                (rotation_id, next_provider_index)
            VALUES ('signal_verification', 0)
            """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS ai_verification_attempts (
                id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
                job_id BIGINT UNSIGNED NOT NULL,
                signal_id BIGINT UNSIGNED NOT NULL,
                attempt_number SMALLINT UNSIGNED NOT NULL,
                provider_id VARCHAR(64)
                    CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
                model_id VARCHAR(255) NOT NULL,
                status ENUM(
                    'started', 'response_received', 'succeeded', 'failed'
                ) NOT NULL DEFAULT 'started',
                error_type VARCHAR(64) NULL,
                error_message VARCHAR(4000) NULL,
                started_at_utc DATETIME(6) NOT NULL
                    DEFAULT CURRENT_TIMESTAMP(6),
                completed_at_utc DATETIME(6) NULL,
                UNIQUE KEY uq_ai_verification_attempts_job_number
                    (job_id, attempt_number),
                INDEX idx_ai_verification_attempts_signal
                    (signal_id, started_at_utc),
                CONSTRAINT fk_ai_verification_attempts_job
                    FOREIGN KEY (job_id) REFERENCES ai_verification_jobs(id)
                    ON DELETE CASCADE
            ) ENGINE=InnoDB
                DEFAULT CHARACTER SET utf8mb4
                COLLATE utf8mb4_unicode_ci
            """
        )
        MarketDataRepository._migrate_ai_verification_attempt_diagnostics(
            cursor
        )
        cursor.execute(
            """
            UPDATE ai_verification_jobs
            SET status = 'pending',
                last_error = 'Odzyskano zadanie po nieoczekiwanym zatrzymaniu API.',
                last_error_type = 'worker_recovery'
            WHERE status = 'processing'
                AND updated_at_utc <
                    UTC_TIMESTAMP(6) - INTERVAL 10 MINUTE
            """
        )
        cursor.execute(
            "DROP TRIGGER IF EXISTS trg_signals_ai_verification_after_insert"
        )
        cursor.execute(
            """
            CREATE TRIGGER trg_signals_ai_verification_after_insert
            AFTER INSERT ON signals
            FOR EACH ROW
            BEGIN
                IF NEW.`signal` IN ('long', 'short')
                    AND NOT EXISTS (
                        SELECT 1
                        FROM algorithms AS signal_algorithm
                        WHERE signal_algorithm.name =
                            NEW.algorithm_name COLLATE utf8mb4_unicode_ci
                            AND signal_algorithm.ai_verification_enabled = FALSE
                    ) THEN
                    INSERT IGNORE INTO ai_verification_jobs (signal_id)
                    VALUES (NEW.id);
                END IF;
            END
            """
        )

    @staticmethod
    def _migrate_transactions_verifier_schema(
        cursor: mysql.connector.cursor.MySQLCursor,
    ) -> None:
        """Dodaje identyfikator modelu i umożliwia osobne transakcje modeli."""
        cursor.execute("SHOW COLUMNS FROM `transactions` LIKE 'verifier_id'")
        if cursor.fetchone() is None:
            cursor.execute(
                """
                ALTER TABLE `transactions`
                ADD COLUMN verifier_id VARCHAR(64)
                    CHARACTER SET ascii COLLATE ascii_bin NULL
                    AFTER signal_id
                """
            )
        cursor.execute(
            """
            UPDATE `transactions`
            SET verifier_id = 'legacy'
            WHERE verifier_id IS NULL OR verifier_id = ''
            """
        )
        cursor.execute(
            """
            ALTER TABLE `transactions`
            MODIFY COLUMN verifier_id VARCHAR(64)
                CHARACTER SET ascii COLLATE ascii_bin NOT NULL
            """
        )

        cursor.execute(
            "SHOW INDEX FROM `transactions` "
            "WHERE Key_name = %s",
            ("uq_transactions_signal_verifier_mode",),
        )
        if not cursor.fetchall():
            cursor.execute(
                """
                ALTER TABLE `transactions`
                ADD UNIQUE KEY uq_transactions_signal_verifier_mode
                    (signal_id, verifier_id, `mode`)
                """
            )
        cursor.execute(
            "SHOW INDEX FROM `transactions` "
            "WHERE Key_name = %s",
            ("uq_transactions_signal_mode",),
        )
        if cursor.fetchall():
            cursor.execute(
                "ALTER TABLE `transactions` "
                "DROP INDEX uq_transactions_signal_mode"
            )

    def _migrate_signal_enum(
        self, cursor: mysql.connector.cursor.MySQLCursor
    ) -> None:
        """Rozszerza istniejący ENUM sygnałów o NONE, również po aktualizacji bazy."""
        cursor.execute("SHOW COLUMNS FROM signals LIKE 'signal'")
        signal_column = cursor.fetchone()
        if signal_column is None:
            raise RuntimeError("Tabela signals nie zawiera kolumny signal.")
        if "'none'" not in str(signal_column[1]).lower():
            cursor.execute(
                """
                ALTER TABLE signals
                MODIFY COLUMN `signal` ENUM('short', 'long', 'none') NOT NULL
                """
            )

    def _migrate_signal_potention_schema(
        self, cursor: mysql.connector.cursor.MySQLCursor
    ) -> None:
        """Aktualizuje kolumny tabeli wyników sygnałów bez utraty dotychczasowych sald."""
        cursor.execute("SHOW COLUMNS FROM signal_potention")
        column_names = {column[0] for column in cursor.fetchall()}

        old_single_candle_columns = (
            "saldo_1st_candle",
            "saldo_2nd_candle",
            "saldo_3rd_candle",
            "saldo_4th_candle",
            "saldo_5th_candle",
        )
        for old_name, new_name in zip(
            old_single_candle_columns,
            SINGLE_CANDLE_BALANCE_COLUMNS[:5],
        ):
            if old_name in column_names and new_name not in column_names:
                cursor.execute(
                    f"""
                    ALTER TABLE signal_potention
                    CHANGE COLUMN `{old_name}` `{new_name}`
                    DECIMAL(20, 5) NULL DEFAULT NULL
                    """
                )
                column_names.remove(old_name)
                column_names.add(new_name)
            elif old_name in column_names and new_name in column_names:
                cursor.execute(
                    f"""
                    UPDATE signal_potention
                    SET `{new_name}` = COALESCE(`{new_name}`, `{old_name}`)
                    """
                )
                cursor.execute(
                    f"ALTER TABLE signal_potention DROP COLUMN `{old_name}`"
                )
                column_names.remove(old_name)

        old_saldo_column = "saldo_10th_candle"
        new_saldo_column = "saldo_10aggr_candles"
        if old_saldo_column in column_names and new_saldo_column not in column_names:
            cursor.execute(
                """
                UPDATE signal_potention
                SET saldo_10th_candle = TRUNCATE(saldo_10th_candle, 5)
                """
            )
            cursor.execute(
                """
                ALTER TABLE signal_potention
                CHANGE COLUMN saldo_10th_candle saldo_10aggr_candles
                DECIMAL(20, 5) NULL DEFAULT NULL
                """
            )
            column_names.remove(old_saldo_column)
            column_names.add(new_saldo_column)
        elif old_saldo_column in column_names and new_saldo_column in column_names:
            cursor.execute(
                """
                UPDATE signal_potention
                SET saldo_10aggr_candles =
                    COALESCE(
                        saldo_10aggr_candles,
                        TRUNCATE(saldo_10th_candle, 5)
                    )
                """
            )
            cursor.execute(
                "ALTER TABLE signal_potention DROP COLUMN saldo_10th_candle"
            )
            column_names.remove(old_saldo_column)

        column_renames = (
            (
                "max_candle",
                "best_candle_20_minute",
                "INT NULL DEFAULT NULL",
            ),
            (
                "100zl_deal",
                "100zl_deal_20",
                "DECIMAL(20, 5) NULL DEFAULT NULL",
            ),
            (
                "spread",
                "average_spread",
                "DECIMAL(20, 5) NOT NULL",
            ),
        )
        for old_name, new_name, column_definition in column_renames:
            if old_name in column_names and new_name not in column_names:
                cursor.execute(
                    f"""
                    ALTER TABLE signal_potention
                    CHANGE COLUMN `{old_name}` `{new_name}`
                    {column_definition}
                    """
                )
                column_names.remove(old_name)
                column_names.add(new_name)
            elif old_name in column_names and new_name in column_names:
                cursor.execute(
                    f"""
                    UPDATE signal_potention
                    SET `{new_name}` = COALESCE(`{new_name}`, `{old_name}`)
                    """
                )
                cursor.execute(
                    f"ALTER TABLE signal_potention DROP COLUMN `{old_name}`"
                )
                column_names.remove(old_name)

        if "saldo_20_aggr_candles" not in column_names:
            cursor.execute(
                """
                ALTER TABLE signal_potention
                ADD COLUMN saldo_20_aggr_candles
                DECIMAL(20, 5) NULL DEFAULT NULL
                    AFTER saldo_10aggr_candles
                """
            )
            column_names.add("saldo_20_aggr_candles")

        if "best_candle_20_minute" not in column_names:
            cursor.execute(
                """
                ALTER TABLE signal_potention
                ADD COLUMN best_candle_20_minute INT NULL DEFAULT NULL
                    AFTER saldo_20_aggr_candles
                """
            )
            column_names.add("best_candle_20_minute")

        if "100zl_deal_20" not in column_names:
            cursor.execute(
                """
                ALTER TABLE signal_potention
                ADD COLUMN `100zl_deal_20` DECIMAL(20, 5) NULL DEFAULT NULL
                    AFTER best_candle_20_minute
                """
            )
            column_names.add("100zl_deal_20")

        old_60_minute_column = "best_candle_60_datetime"
        new_60_minute_column = "best_candle_60_minute"
        if old_60_minute_column in column_names:
            if new_60_minute_column in column_names:
                cursor.execute(
                    "ALTER TABLE signal_potention "
                    "DROP COLUMN best_candle_60_datetime"
                )
            else:
                cursor.execute(
                    """
                    UPDATE signal_potention
                    SET best_candle_60_datetime = NULL
                    """
                )
                cursor.execute(
                    """
                    ALTER TABLE signal_potention
                    CHANGE COLUMN best_candle_60_datetime
                        best_candle_60_minute INT NULL DEFAULT NULL
                    """
                )
                column_names.add(new_60_minute_column)
            column_names.remove(old_60_minute_column)

        new_60_minute_columns = (
            (
                "best_candle_60_minute",
                "INT NULL DEFAULT NULL",
                "`100zl_deal_20`",
            ),
            (
                "saldo_60_aggr_candles",
                "DECIMAL(20, 5) NULL DEFAULT NULL",
                "best_candle_60_minute",
            ),
            (
                "100zl_deal_60",
                "DECIMAL(20, 5) NULL DEFAULT NULL",
                "saldo_60_aggr_candles",
            ),
        )
        for column_name, column_definition, previous_column in (
            new_60_minute_columns
        ):
            if column_name not in column_names:
                cursor.execute(
                    f"""
                    ALTER TABLE signal_potention
                    ADD COLUMN `{column_name}` {column_definition}
                        AFTER {previous_column}
                    """
                )
                column_names.add(column_name)

        average_columns_added = []
        for column_name, previous_column in (
            ("average_saldo_20_minutes", "saldo_20_aggr_candles"),
            ("average_saldo_60_minutes", "saldo_60_aggr_candles"),
        ):
            if column_name not in column_names:
                cursor.execute(
                    f"""
                    ALTER TABLE signal_potention
                    ADD COLUMN `{column_name}`
                        DECIMAL(20, 5) NULL DEFAULT NULL
                        AFTER `{previous_column}`
                    """
                )
                column_names.add(column_name)
                average_columns_added.append(column_name)

        if "average_spread" not in column_names:
            cursor.execute(
                """
                ALTER TABLE signal_potention
                ADD COLUMN average_spread
                    DECIMAL(20, 5) NOT NULL DEFAULT 0.0003
                    AFTER `100zl_deal_60`
                """
            )
            column_names.add("average_spread")

        if "potential_calculated" not in column_names:
            cursor.execute(
                """
                ALTER TABLE signal_potention
                ADD COLUMN potential_calculated
                    BOOLEAN NOT NULL DEFAULT FALSE
                    AFTER average_spread
                """
            )
            cursor.execute(
                """
                UPDATE signal_potention
                SET potential_calculated = TRUE
                WHERE best_candle_60_minute IS NOT NULL
                """
            )
            column_names.add("potential_calculated")

        if average_columns_added:
            average_expressions = {}
            for window_minutes in (20, 60):
                candle_columns = SINGLE_CANDLE_BALANCE_COLUMNS[
                    :window_minutes
                ]
                balance_sum = " + ".join(
                    f"COALESCE(`{column_name}`, 0)"
                    for column_name in candle_columns
                )
                balance_count = " + ".join(
                    f"IF(`{column_name}` IS NULL, 0, 1)"
                    for column_name in candle_columns
                )
                average_expressions[
                    f"average_saldo_{window_minutes}_minutes"
                ] = (
                    f"CASE WHEN ({balance_count}) > 0 "
                    f"THEN TRUNCATE(({balance_sum}) / ({balance_count}), 5) "
                    "ELSE NULL END"
                )
            cursor.execute(
                f"""
                UPDATE signal_potention
                SET average_saldo_20_minutes = COALESCE(
                        average_saldo_20_minutes,
                        {average_expressions["average_saldo_20_minutes"]}
                    ),
                    average_saldo_60_minutes = COALESCE(
                        average_saldo_60_minutes,
                        {average_expressions["average_saldo_60_minutes"]}
                    )
                WHERE potential_calculated = TRUE
                """
            )

        missing_single_candle_columns = [
            column_name
            for column_name in SINGLE_CANDLE_BALANCE_COLUMNS[5:]
            if column_name not in column_names
        ]
        if missing_single_candle_columns:
            added_columns = ",\n".join(
                f"ADD COLUMN `{column_name}` "
                "DECIMAL(20, 5) NULL DEFAULT NULL"
                for column_name in missing_single_candle_columns
            )
            cursor.execute(
                f"ALTER TABLE signal_potention {added_columns}"
            )
            column_names.update(missing_single_candle_columns)

        decimal_columns = {
            column_name: "DECIMAL(20, 5) NULL DEFAULT NULL"
            for column_name in SINGLE_CANDLE_BALANCE_COLUMNS
        }
        decimal_columns.update({
            "saldo_10aggr_candles": "DECIMAL(20, 5) NULL DEFAULT NULL",
            "saldo_20_aggr_candles": "DECIMAL(20, 5) NULL DEFAULT NULL",
            "average_saldo_20_minutes": "DECIMAL(20, 5) NULL DEFAULT NULL",
            "saldo_60_aggr_candles": "DECIMAL(20, 5) NULL DEFAULT NULL",
            "average_saldo_60_minutes": "DECIMAL(20, 5) NULL DEFAULT NULL",
            "100zl_deal_20": "DECIMAL(20, 5) NULL DEFAULT NULL",
            "100zl_deal_60": "DECIMAL(20, 5) NULL DEFAULT NULL",
            "average_spread": "DECIMAL(20, 5) NOT NULL",
        })
        cursor.execute("SHOW COLUMNS FROM signal_potention")
        column_types = {
            column[0]: str(column[1]).replace(" ", "").lower()
            for column in cursor.fetchall()
        }
        columns_to_update = [
            column_name
            for column_name in decimal_columns
            if column_types.get(column_name) != "decimal(20,5)"
        ]
        if columns_to_update:
            truncated_values = ", ".join(
                f"`{column_name}` = TRUNCATE(`{column_name}`, 5)"
                for column_name in columns_to_update
            )
            cursor.execute(
                f"UPDATE signal_potention SET {truncated_values}"
            )
            modified_columns = ", ".join(
                f"MODIFY COLUMN `{column_name}` {decimal_columns[column_name]}"
                for column_name in columns_to_update
            )
            cursor.execute(
                f"ALTER TABLE signal_potention {modified_columns}"
            )

        cursor.execute("SHOW COLUMNS FROM signal_potention")
        column_order = [column[0] for column in cursor.fetchall()]
        first_candle_index = column_order.index(SINGLE_CANDLE_BALANCE_COLUMNS[0])
        signal_id_index = column_order.index("signal_id")
        candle_columns_are_contiguous = (
            first_candle_index == signal_id_index + 1
            and all(
                column_order[first_candle_index + candle_number]
                == column_name
                for candle_number, column_name in enumerate(
                    SINGLE_CANDLE_BALANCE_COLUMNS
                )
            )
        )
        if not candle_columns_are_contiguous:
            column_moves = []
            previous_column = "signal_id"
            for column_name in SINGLE_CANDLE_BALANCE_COLUMNS:
                column_moves.append(
                    f"MODIFY COLUMN `{column_name}` "
                    f"{decimal_columns[column_name]} AFTER `{previous_column}`"
                )
                previous_column = column_name
            cursor.execute(
                "ALTER TABLE signal_potention " + ", ".join(column_moves)
            )
        cursor.execute(
            "ALTER TABLE signal_potention ALTER COLUMN average_spread DROP DEFAULT"
        )

    def _sync_signal_potention_spreads(
        self,
        cursor: mysql.connector.cursor.MySQLCursor,
        source: CandleSource = CandleSource.IBKR,
    ) -> None:
        """Uzupełnia brakujące potencjały bez zmieniania istniejących spreadów.

        Sygnały wzorcowe otrzymują wpis wyłącznie wtedy, gdy świeca źródłowa
        brokera zapisanego przy sygnale zawiera ceny bid i ask. Pozostałe
        sygnały zachowują dotychczasowe zasady uzupełniania spreadu.
        """
        configured_spreads = (
            self.signal_potential_calculator.SPREADS_BY_PRODUCT
        )
        products = tuple(configured_spreads)
        case_expression = "CASE s.product " + " ".join(
            "WHEN %s THEN %s" for _ in products
        ) + " END"
        case_parameters = tuple(
            value
            for product, spread in configured_spreads.items()
            for value in (product, spread)
        )
        product_placeholders = ", ".join("%s" for _ in products)
        product_parameters = (*case_parameters, *products)

        cursor.execute(
            f"""
            INSERT IGNORE INTO signal_potention (signal_id, average_spread)
            SELECT s.id,
                CASE
                    WHEN s.id <= {LEGACY_CANDLE_SOURCE_MAX_SIGNAL_ID}
                        THEN {case_expression}
                    ELSE source_candle.ask - source_candle.bid
                END
            FROM signals AS s
            LEFT JOIN {source.table} AS source_candle
                ON source_candle.symbol = s.product
                AND DATE_SUB(
                    source_candle.datetime,
                    INTERVAL source_candle.utc_offset_minutes MINUTE
                ) = TIMESTAMPADD(
                    SECOND, s.source_timestamp, '1970-01-01 00:00:00'
                )
            WHERE s.`signal` IN ('short', 'long')
                AND s.candle_source = '{source.value}'
                AND s.algorithm_name NOT IN (
                    {", ".join(["%s"] * len(HUMAN_REFERENCE_STRATEGY_NAMES))}
                )
                AND s.product IN ({product_placeholders})
                AND (
                    s.id <= {LEGACY_CANDLE_SOURCE_MAX_SIGNAL_ID}
                    OR (
                        source_candle.bid IS NOT NULL
                        AND source_candle.ask IS NOT NULL
                    )
                )
            """,
            (*product_parameters, *HUMAN_REFERENCE_STRATEGY_NAMES),
        )
        active_human_placeholders = ", ".join(
            "%s" for _ in HUMAN_ACTIVE_REFERENCE_STRATEGY_NAMES
        )
        cursor.execute(
            f"""
            INSERT IGNORE INTO signal_potention (signal_id, average_spread)
            SELECT s.id, source_candle.ask - source_candle.bid
            FROM signals AS s
            INNER JOIN {source.table} AS source_candle
                ON source_candle.symbol = s.product
                AND DATE_SUB(
                    source_candle.datetime,
                    INTERVAL source_candle.utc_offset_minutes MINUTE
                ) = TIMESTAMPADD(
                    SECOND, s.source_timestamp, '1970-01-01 00:00:00'
                )
            WHERE s.`signal` IN ('short', 'long')
                AND s.candle_source = '{source.value}'
                AND s.algorithm_name IN ({active_human_placeholders})
                AND source_candle.bid IS NOT NULL
                AND source_candle.ask IS NOT NULL
            """,
            tuple(HUMAN_ACTIVE_REFERENCE_STRATEGY_NAMES),
        )

    def _migrate_candle_timestamps(
        self, cursor: mysql.connector.cursor.MySQLCursor
    ) -> None:
        """Przekształca wcześniej zapisane znaczniki UTC na czas Europe/Warsaw."""
        cursor.execute("SHOW COLUMNS FROM candles LIKE %s", ("utc_offset_minutes",))
        offset_column = cursor.fetchone()
        if offset_column is None:
            cursor.execute(
                """
                ALTER TABLE candles
                ADD COLUMN utc_offset_minutes SMALLINT NOT NULL DEFAULT 32767
                """
            )

        cursor.execute("SHOW KEYS FROM candles WHERE Key_name = 'PRIMARY'")
        primary_key_columns = [key[4] for key in cursor.fetchall()]
        expected_primary_key = ["symbol", "datetime", "utc_offset_minutes"]
        if primary_key_columns != expected_primary_key:
            cursor.execute(
                """
                ALTER TABLE candles
                DROP PRIMARY KEY,
                ADD PRIMARY KEY (symbol, datetime, utc_offset_minutes)
                """
            )

        cursor.execute(
            """
            SELECT symbol, datetime
            FROM candles
            WHERE utc_offset_minutes = 32767
            """
        )
        for symbol, previous_utc_datetime in cursor.fetchall():
            utc_datetime = previous_utc_datetime.replace(tzinfo=timezone.utc)
            warsaw_datetime = utc_datetime.astimezone(WARSAW_TIME_ZONE)
            local_datetime = warsaw_datetime.replace(tzinfo=None)
            offset_minutes = int(warsaw_datetime.utcoffset().total_seconds() // 60)
            cursor.execute(
                """
                UPDATE candles
                SET datetime = %s, utc_offset_minutes = %s
                WHERE symbol = %s AND datetime = %s
                    AND utc_offset_minutes = 32767
                """,
                (local_datetime, offset_minutes, symbol, previous_utc_datetime),
            )

    def _migrate_candle_insert_date(
        self, cursor: mysql.connector.cursor.MySQLCursor
    ) -> None:
        """Dodaje domyślny czas zapisu, zachowując NULL dla starych rekordów.

        Args:
            cursor: Kursor połączenia używany do sprawdzenia i zmiany schematu.

        Returns:
            None.

        Raises:
            mysql.connector.Error: Gdy baza nie może odczytać lub zmienić schematu.
        """
        for table_name in ("candles", "candles_IBKR"):
            cursor.execute(
                f"SHOW COLUMNS FROM {table_name} LIKE %s", ("insert_date",)
            )
            column_info = cursor.fetchone()
            if column_info is None:
                cursor.execute(
                    f"""
                    ALTER TABLE {table_name}
                    ADD COLUMN insert_date TIMESTAMP(6) NULL DEFAULT NULL
                    """
                )
                needs_default = True
            else:
                default_value = column_info[4]
                needs_default = (
                    default_value is None
                    or str(default_value).upper()
                    not in {"CURRENT_TIMESTAMP", "CURRENT_TIMESTAMP(6)"}
                )
            if needs_default:
                cursor.execute(
                    f"""
                    ALTER TABLE {table_name}
                    ALTER COLUMN insert_date SET DEFAULT (CURRENT_TIMESTAMP(6))
                    """
                )

    @staticmethod
    def _migrate_signal_candle_source(
        cursor: mysql.connector.cursor.MySQLCursor,
    ) -> None:
        """Zapisuje przy każdym sygnale, z którego brokera są jego świece.

        Dotychczasowe sygnały zostają IBKR. Domyślna wartość nowych wierszy to
        aktywne źródło, więc obejmuje każdą drogę zapisu (także osobne
        procesy algorytmów) bez zmian w ich kodzie.

        Args:
            cursor: Kursor otwartej transakcji inicjalizacji.

        Raises:
            mysql.connector.Error: Gdy MySQL odrzuci zmianę.
        """
        cursor.execute("SHOW COLUMNS FROM signals LIKE %s", ("candle_source",))
        if cursor.fetchone() is None:
            cursor.execute(
                "ALTER TABLE signals ADD COLUMN candle_source "
                "ENUM('IBKR', 'CTRADER') NOT NULL DEFAULT 'IBKR'"
            )
        cursor.execute(
            "ALTER TABLE signals ALTER COLUMN candle_source "
            f"SET DEFAULT '{active_candle_source().value}'"
        )

    def save_candle(
        self,
        candle: CandleRecord,
    ) -> tuple[int, int, str, int]:
        """Zapisuje świecę legacy i zwraca liczbę wykrytych luk."""
        return self.save_candles([candle], detect_gaps=True)

    def save_ctrader_signals(
        self,
        candle: IBKRCandleRecord,
        signal: Signal | None = None,
        grok45_v2_signal: Grok45SignalRecord | None = None,
    ) -> tuple[bool, int]:
        """Zapisuje sygnały i transakcje po zamkniętej świecy cTrader.

        Sama świeca jest już zapisana przez wątek cTrader, więc tu powstają
        tylko sygnały, potencjał i przeliczenia transakcji.

        Args:
            candle: Świeca cTrader w formacie używanym przez strategie.
            signal: Opcjonalny sygnał podstawowej strategii EUR/USD.
            grok45_v2_signal: Opcjonalny sygnał strategii Grok EUR/USD.

        Returns:
            ``(True, liczba sygnałów)`` albo ``(False, 0)`` poza sesją rynku.

        Raises:
            mysql.connector.Error: Gdy zapis do bazy danych się nie powiedzie.
            ValueError: Gdy podczas zapisu wystąpi nieprawidłowa wartość.
        """
        return self.save_ibkr_candle(
            candle, signal, grok45_v2_signal, source=CandleSource.CTRADER
        )

    def save_ibkr_candle(
        self,
        candle: IBKRCandleRecord,
        signal: Signal | None = None,
        grok45_v2_signal: Grok45SignalRecord | None = None,
        source: CandleSource = CandleSource.IBKR,
    ) -> tuple[bool, int]:
        """Zapisuje świecę IBKR i przetwarza sygnały powstałe na jej podstawie.

        Args:
            candle: Zweryfikowana świeca z czasem i kwotowaniami bid/ask.
            signal: Opcjonalny sygnał podstawowej strategii EUR/USD.
            grok45_v2_signal: Opcjonalny sygnał strategii Grok EUR/USD.
            source: Broker świecy; dla cTrader świecy nie zapisujemy tutaj.

        Returns:
            Informację o zapisie świecy i liczbę zapisanych sygnałów.

        Raises:
            mysql.connector.Error: Gdy zapis do bazy danych się nie powiedzie.
            ValueError: Gdy podczas zapisu wystąpi nieprawidłowa wartość.
        """
        if not self._is_market_open(
            candle.symbol, candle.datetime.astimezone(timezone.utc)
        ):
            return False, 0

        candle_datetime_local = candle.datetime.astimezone(WARSAW_TIME_ZONE)
        local_datetime = candle_datetime_local.replace(tzinfo=None)
        offset_minutes = int(
            candle_datetime_local.utcoffset().total_seconds() // 60
        )
        connection = mysql.connector.connect(**self.database_settings)
        cursor = None
        try:
            cursor = connection.cursor()
            cursor.execute(
                """
                INSERT INTO products (symbol) VALUES (%s)
                ON DUPLICATE KEY UPDATE symbol = VALUES(symbol)
                """,
                (candle.symbol,),
            )
            if source is CandleSource.IBKR:
                cursor.execute(
                    """
                    INSERT INTO candles_IBKR
                        (symbol, datetime, open, high, low, close, volume,
                         bid, ask, utc_offset_minutes)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON DUPLICATE KEY UPDATE
                        open = VALUES(open),
                        high = VALUES(high),
                        low = VALUES(low),
                        close = VALUES(close),
                        volume = VALUES(volume),
                        bid = COALESCE(VALUES(bid), bid),
                        ask = COALESCE(VALUES(ask), ask)
                    """,
                    (
                        candle.symbol,
                        local_datetime,
                        candle.open,
                        candle.high,
                        candle.low,
                        candle.close,
                        candle.volume,
                        candle.bid,
                        candle.ask,
                        offset_minutes,
                    ),
                )
            signal_save_count = 0
            candle_spread = None
            if candle.bid is not None and candle.ask is not None:
                candle_spread = candle.ask - candle.bid
            if source is CandleSource.CTRADER and candle_spread is None:
                if signal is not None or grok45_v2_signal is not None:
                    logger.warning(
                        "cTrader: brak bid/ask dla %s (%s); sygnał pominięty.",
                        candle.symbol,
                        candle.datetime.isoformat(),
                    )
                signal = grok45_v2_signal = None
            if signal is not None and candle_spread is None:
                raise ValueError(
                    "Nie można zapisać sygnału bez spreadu ask-bid świecy IBKR."
                )
            if signal is not None and self._insert_signal(
                cursor, signal, candle_spread
            ):
                signal_save_count += 1
            if grok45_v2_signal is not None and self._insert_grok45_signal(
                cursor,
                grok45_v2_signal,
                spread_price=candle_spread,
            ):
                signal_save_count += 1
            potential_arguments = (
                {} if source is CandleSource.IBKR else {"source": source}
            )
            self.signal_potential_calculator.update_pending(
                cursor, {candle.symbol}, **potential_arguments
            )
            tracker = (
                TransactionTracker()
                if source is CandleSource.IBKR
                else TransactionTracker(source)
            )
            tracker.process_candles(cursor, [candle])
            TransactionVariantService().sync_open_variants_safely(
                cursor, [candle.symbol]
            )
            connection.commit()
            return True, signal_save_count
        except (mysql.connector.Error, ValueError):
            connection.rollback()
            raise
        finally:
            if cursor is not None:
                cursor.close()
            connection.close()

    def has_ibkr_candle(self, candle: IBKRCandleRecord) -> bool:
        """Sprawdza, czy baza zawiera dokładnie przekazaną świecę IBKR.

        Brak bid/ask w przekazanej świecy nie jest różnicą, bo zapis zachowuje
        wtedy wcześniej zebrane kwotowania.

        Args:
            candle: Świeca, której trwały zapis ma zostać zweryfikowany.

        Returns:
            True, jeśli rekord ma ten sam symbol, czas i wartości danych.

        Raises:
            mysql.connector.Error: Gdy odczyt z bazy danych się nie powiedzie.
        """
        local_datetime = candle.datetime.astimezone(
            WARSAW_TIME_ZONE
        ).replace(tzinfo=None)
        offset_minutes = int(
            candle.datetime.astimezone(WARSAW_TIME_ZONE)
            .utcoffset()
            .total_seconds()
            // 60
        )
        connection = mysql.connector.connect(**self.database_settings)
        try:
            cursor = connection.cursor()
            try:
                cursor.execute(
                    """
                    SELECT 1
                    FROM candles_IBKR
                    WHERE symbol = %s
                        AND datetime = %s
                        AND utc_offset_minutes = %s
                        AND open = %s
                        AND high = %s
                        AND low = %s
                        AND close = %s
                        AND volume <=> %s
                        AND (%s IS NULL OR bid <=> %s)
                        AND (%s IS NULL OR ask <=> %s)
                    LIMIT 1
                    """,
                    (
                        candle.symbol,
                        local_datetime,
                        offset_minutes,
                        candle.open,
                        candle.high,
                        candle.low,
                        candle.close,
                        candle.volume,
                        candle.bid,
                        candle.bid,
                        candle.ask,
                        candle.ask,
                    ),
                )
                return cursor.fetchone() is not None
            finally:
                cursor.close()
        finally:
            connection.close()

    def fetch_latest_ibkr_candle_times(self) -> dict[str, datetime]:
        """Pobiera ostatni znacznik UTC z tabeli świec IBKR dla symboli.

        Returns:
            Mapę symbolu na ostatni zapisany czas UTC.

        Raises:
            mysql.connector.Error: Gdy zapytanie do bazy danych się nie powiedzie.
        """
        connection = mysql.connector.connect(**self.database_settings)
        try:
            cursor = connection.cursor()
            try:
                cursor.execute(
                    """
                    SELECT
                        symbol,
                        MAX(TIMESTAMPADD(
                            MINUTE,
                            -utc_offset_minutes,
                            datetime
                        )) AS latest_utc
                    FROM candles_IBKR
                    GROUP BY symbol
                    """
                )
                latest_by_symbol = {}
                for symbol, latest_time in cursor.fetchall():
                    if latest_time.tzinfo is None:
                        latest_time = latest_time.replace(tzinfo=timezone.utc)
                    else:
                        latest_time = latest_time.astimezone(timezone.utc)
                    latest_by_symbol[str(symbol)] = latest_time
                return latest_by_symbol
            finally:
                cursor.close()
        finally:
            connection.close()

    def fetch_latest_ibkr_candle_time(
        self, symbol: str
    ) -> datetime | None:
        """Pobiera ostatnią świecę UTC jednego symbolu z indeksem bazy.

        Args:
            symbol: Symbol produktu z tabeli ``candles_IBKR``.

        Returns:
            Czas ostatniej świecy UTC albo None, jeśli symbol nie ma danych.

        Raises:
            mysql.connector.Error: Gdy zapytanie do bazy danych się nie powiedzie.
        """
        connection = mysql.connector.connect(**self.database_settings)
        try:
            cursor = connection.cursor()
            try:
                cursor.execute(
                    """
                    SELECT MAX(TIMESTAMPADD(
                        MINUTE,
                        -utc_offset_minutes,
                        datetime
                    ))
                    FROM candles_IBKR
                    WHERE symbol = %s
                    """,
                    (symbol,),
                )
                row = cursor.fetchone()
                if row is None or row[0] is None:
                    return None
                latest_time = row[0]
                if latest_time.tzinfo is None:
                    return latest_time.replace(tzinfo=timezone.utc)
                return latest_time.astimezone(timezone.utc)
            finally:
                cursor.close()
        finally:
            connection.close()

    def save_ibkr_candles(self, candles: list[IBKRCandleRecord]) -> int:
        """Zapisuje paczkę świec IBKR bez tworzenia duplikatów rekordów.

        Args:
            candles: Zweryfikowane świece z czasem i kwotowaniami bid/ask.

        Returns:
            Liczbę unikalnych świec z otwartych sesji przekazanych do zapisu.

        Raises:
            mysql.connector.Error: Gdy zapis paczki do bazy się nie powiedzie.
            ValueError: Gdy podczas zapisu wystąpi nieprawidłowa wartość.
        """
        unique_candles: dict[tuple[str, datetime], IBKRCandleRecord] = {}
        for candle in candles:
            candle_time_utc = candle.datetime.astimezone(timezone.utc)
            unique_candles[(candle.symbol, candle_time_utc)] = candle

        open_candles = [
            candle
            for candle in unique_candles.values()
            if self._is_market_open(
                candle.symbol, candle.datetime.astimezone(timezone.utc)
            )
        ]
        if not open_candles:
            return 0

        candle_values = []
        product_symbols = set()
        for candle in open_candles:
            candle_datetime_local = candle.datetime.astimezone(WARSAW_TIME_ZONE)
            local_datetime = candle_datetime_local.replace(tzinfo=None)
            offset_minutes = int(
                candle_datetime_local.utcoffset().total_seconds() // 60
            )
            product_symbols.add(candle.symbol)
            candle_values.append(
                (
                    candle.symbol,
                    local_datetime,
                    candle.open,
                    candle.high,
                    candle.low,
                    candle.close,
                    candle.volume,
                    candle.bid,
                    candle.ask,
                    offset_minutes,
                )
            )

        connection = mysql.connector.connect(**self.database_settings)
        cursor = None
        try:
            cursor = connection.cursor()
            cursor.executemany(
                """
                INSERT INTO products (symbol) VALUES (%s)
                ON DUPLICATE KEY UPDATE symbol = VALUES(symbol)
                """,
                [(symbol,) for symbol in sorted(product_symbols)],
            )
            cursor.executemany(
                """
                INSERT INTO candles_IBKR
                    (symbol, datetime, open, high, low, close, volume,
                     bid, ask, utc_offset_minutes)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON DUPLICATE KEY UPDATE
                    open = VALUES(open),
                    high = VALUES(high),
                    low = VALUES(low),
                    close = VALUES(close),
                    volume = VALUES(volume),
                    bid = COALESCE(VALUES(bid), bid),
                    ask = COALESCE(VALUES(ask), ask)
                """,
                candle_values,
            )
            self.signal_potential_calculator.update_pending(
                cursor, product_symbols
            )
            TransactionTracker().process_candles(cursor, open_candles)
            TransactionVariantService().sync_open_variants_safely(
                cursor, sorted({candle.symbol for candle in open_candles})
            )
            connection.commit()
            return len(candle_values)
        except (mysql.connector.Error, ValueError):
            connection.rollback()
            raise
        finally:
            if cursor is not None:
                cursor.close()
            connection.close()

    def save_candles(
        self,
        candles: list[CandleRecord],
        detect_gaps: bool = False,
    ) -> tuple[int, int, str, int]:
        """Zapisuje świece legacy bez używania ich do obliczeń strategii."""
        candle_values = []
        product_symbols = set()
        newly_detected_gap_count = 0
        open_market_candles = [
            candle
            for candle in candles
            if self._is_market_open(
                candle.symbol,
                candle.datetime.astimezone(timezone.utc)
            )
        ]
        if not open_market_candles:
            return 0, 0, "", False

        for candle in open_market_candles:
            candle_datetime_local = candle.datetime.astimezone(WARSAW_TIME_ZONE)
            local_datetime = candle_datetime_local.replace(tzinfo=None)
            offset_minutes = int(candle_datetime_local.utcoffset().total_seconds() // 60)
            product_symbols.add(candle.symbol)
            candle_values.append(
                (
                    candle.symbol,
                    local_datetime,
                    candle.open,
                    candle.high,
                    candle.low,
                    candle.close,
                    candle.volume,
                    offset_minutes,
                )
            )

        connection = mysql.connector.connect(**self.database_settings)
        cursor = None
        try:
            cursor = connection.cursor()
            cursor.executemany(
                """
                INSERT INTO products (symbol) VALUES (%s)
                ON DUPLICATE KEY UPDATE symbol = VALUES(symbol)
                """,
                [(symbol,) for symbol in product_symbols],
            )
            if detect_gaps:
                for candle in open_market_candles:
                    newly_detected_gap_count += self._detect_gaps_before_candle(
                        cursor, candle
                    )
            cursor.executemany(
                """
                INSERT INTO candles
                    (symbol, datetime, open, high, low, close, volume,
                     utc_offset_minutes)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                ON DUPLICATE KEY UPDATE
                    open = VALUES(open),
                    high = VALUES(high),
                    low = VALUES(low),
                    close = VALUES(close),
                    volume = VALUES(volume)
                """,
                candle_values,
            )
            current_utc = datetime.now(timezone.utc).replace(tzinfo=None)
            cursor.executemany(
                """
                UPDATE candle_gaps
                SET status = 'filled', filled_at_utc = %s
                WHERE symbol = %s AND candle_datetime_utc = %s
                    AND status = 'missing'
                """,
                [
                    (
                        current_utc,
                        candle.symbol,
                        candle.datetime.astimezone(timezone.utc).replace(tzinfo=None),
                    )
                    for candle in open_market_candles
                ],
            )
            connection.commit()
        except (mysql.connector.Error, ValueError):
            connection.rollback()
            raise
        finally:
            if cursor is not None:
                cursor.close()
            connection.close()
        latest_saved_candle = max(
            open_market_candles,
            key=lambda item: item.datetime.astimezone(timezone.utc),
        )
        latest_saved_time = _format_api_timestamp(
            latest_saved_candle.datetime.astimezone(timezone.utc)
        )
        return (
            newly_detected_gap_count,
            len(open_market_candles),
            latest_saved_time,
            0,
        )

    def _detect_gaps_before_candle(
        self, cursor: mysql.connector.cursor.MySQLCursor, candle: CandleRecord
    ) -> int:
        """Rejestruje brakujące minuty handlowe między poprzednią świecą a nową."""
        current_utc = candle.datetime.astimezone(timezone.utc)
        cursor.execute(
            """
            SELECT datetime, utc_offset_minutes
            FROM candles
            WHERE symbol = %s
                AND DATE_SUB(datetime, INTERVAL utc_offset_minutes MINUTE) < %s
            ORDER BY DATE_SUB(datetime, INTERVAL utc_offset_minutes MINUTE) DESC
            LIMIT 1
            """,
            (candle.symbol, current_utc.replace(tzinfo=None)),
        )
        previous_row = cursor.fetchone()
        if previous_row is None:
            return 0

        previous_utc = previous_row[0].replace(
            tzinfo=timezone(timedelta(minutes=previous_row[1]))
        ).astimezone(timezone.utc)
        missing_times = []
        missing_time = previous_utc + timedelta(minutes=1)
        while missing_time < current_utc:
            if self._is_market_open(candle.symbol, missing_time):
                missing_times.append(missing_time)
            missing_time += timedelta(minutes=1)
        return self._upsert_candle_gaps(
            cursor, candle.symbol, missing_times, count_new_records=True
        )

    @staticmethod
    def _upsert_candle_gaps(
        cursor: mysql.connector.cursor.MySQLCursor,
        symbol: str,
        missing_times: list[datetime],
        count_new_records: bool = False,
    ) -> int:
        """Zapisuje lub ponownie otwiera wpisy luk, nie tworząc duplikatów."""
        if not missing_times:
            return 0

        detected_at_utc = datetime.now(timezone.utc).replace(tzinfo=None)
        gap_values = [
            (
                symbol,
                missing_time.astimezone(timezone.utc).replace(tzinfo=None),
                detected_at_utc,
            )
            for missing_time in missing_times
        ]
        upsert_query = """
            INSERT INTO candle_gaps
                (symbol, candle_datetime_utc, status, detected_at_utc)
            VALUES (%s, %s, 'missing', %s)
            ON DUPLICATE KEY UPDATE
                detected_at_utc = IF(
                    status = 'filled', VALUES(detected_at_utc),
                    detected_at_utc
                ),
                filled_at_utc = IF(status = 'filled', NULL, filled_at_utc),
                status = 'missing'
            """
        if not count_new_records:
            cursor.executemany(upsert_query, gap_values)
            return 0

        newly_detected_count = 0
        for gap_value in gap_values:
            cursor.execute(upsert_query, gap_value)
            if cursor.rowcount > 0:
                newly_detected_count += 1
        return newly_detected_count

    def fetch_candle_history(self, symbol: str) -> list[Candle]:
        """Pobiera świece symbolu w kolejności UTC do odtworzenia stanu strategii."""
        connection = mysql.connector.connect(**self.database_settings)
        try:
            cursor = connection.cursor()
            try:
                cursor.execute(
                    f"""
                    SELECT datetime, utc_offset_minutes, open, high, low, close,
                           volume
                    FROM {active_candle_source().table}
                    WHERE symbol = %s
                    ORDER BY DATE_SUB(
                        datetime, INTERVAL utc_offset_minutes MINUTE
                    ) ASC
                    """,
                    (symbol,),
                )
                rows = cursor.fetchall()
                return [
                    Candle(
                        timestamp=candle_datetime.replace(
                            tzinfo=timezone(timedelta(minutes=offset_minutes))
                        ).astimezone(timezone.utc),
                        open=float(open_price),
                        high=float(high_price),
                        low=float(low_price),
                        close=float(close_price),
                        volume=float(volume) if volume is not None else None,
                    )
                    for (
                        candle_datetime,
                        offset_minutes,
                        open_price,
                        high_price,
                        low_price,
                        close_price,
                        volume,
                    ) in rows
                ]
            finally:
                cursor.close()
        finally:
            connection.close()

    def fetch_recent_candle_history(
        self, symbol: str, limit: int, cutoff: datetime
    ) -> list[dict[str, Any]]:
        """Pobiera ograniczoną historię do otwarcia cutoff, zachowując czas UTC."""
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            raise ValueError("Limit historii musi być dodatnią liczbą całkowitą.")
        if cutoff.tzinfo is None or cutoff.utcoffset() is None:
            raise ValueError("Granica historii musi zawierać strefę czasową.")
        cutoff_utc = cutoff.astimezone(timezone.utc).replace(tzinfo=None)
        connection = mysql.connector.connect(**self.database_settings)
        try:
            cursor = connection.cursor()
            try:
                cursor.execute(
                    f"""
                    SELECT datetime, utc_offset_minutes, open, high, low, close,
                           volume, bid, ask
                    FROM {active_candle_source().table}
                    WHERE symbol = %s
                        AND DATE_SUB(
                            datetime, INTERVAL utc_offset_minutes MINUTE
                        ) <= %s
                    ORDER BY DATE_SUB(
                        datetime, INTERVAL utc_offset_minutes MINUTE
                    ) DESC
                    LIMIT %s
                    """,
                    (symbol, cutoff_utc, limit),
                )
                rows = reversed(cursor.fetchall())
                candles = []
                for (
                    local_datetime,
                    offset_minutes,
                    open_price,
                    high,
                    low,
                    close,
                    volume,
                    bid,
                    ask,
                ) in rows:
                    opened_utc = local_datetime.replace(
                        tzinfo=timezone(timedelta(minutes=int(offset_minutes)))
                    ).astimezone(timezone.utc)
                    candles.append(
                        {
                            "timestamp_utc": opened_utc,
                            "open": float(open_price),
                            "high": float(high),
                            "low": float(low),
                            "close": float(close),
                            "volume": float(volume) if volume is not None else None,
                            "bid": float(bid) if bid is not None else None,
                            "ask": float(ask) if ask is not None else None,
                        }
                    )
                return candles
            finally:
                cursor.close()
        finally:
            connection.close()

    def fetch_recent_human_candle_history(
        self,
        symbol: str,
        limit: int,
        cutoff: datetime,
        *,
        source: Literal["legacy", "ibkr"],
    ) -> list[dict[str, Any]]:
        """Pobiera krótką historię świec z tabeli wskazanej przez źródło zapisu.

        Args:
            symbol: Symbol produktu, którego świece należy odczytać.
            limit: Maksymalna liczba zwracanych świec.
            cutoff: Czas otwarcia ostatniej dopuszczonej świecy.
            source: Tabela danych: legacy ``candles`` albo IBKR.

        Returns:
            Świece OHLC w kolejności rosnącej czasu UTC.

        Raises:
            ValueError: Gdy limit, czas albo źródło są nieprawidłowe.
            mysql.connector.Error: Gdy odczyt bazy danych się nie powiedzie.
        """
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            raise ValueError("Limit historii musi być dodatnią liczbą całkowitą.")
        if cutoff.tzinfo is None or cutoff.utcoffset() is None:
            raise ValueError("Granica historii musi zawierać strefę czasową.")
        if source not in {"legacy", "ibkr"}:
            raise ValueError("Źródło historii musi być legacy albo ibkr.")

        # "ibkr" oznacza tu świece na żywo: aktywnego brokera.
        table_name = active_candle_source().table if source == "ibkr" else "candles"
        cutoff_utc = cutoff.astimezone(timezone.utc).replace(tzinfo=None)
        connection = mysql.connector.connect(**self.database_settings)
        try:
            cursor = connection.cursor()
            try:
                cursor.execute(
                    f"""
                    SELECT datetime, utc_offset_minutes, open, high, low, close
                    FROM `{table_name}`
                    WHERE symbol = %s
                        AND DATE_SUB(
                            datetime, INTERVAL utc_offset_minutes MINUTE
                        ) <= %s
                    ORDER BY DATE_SUB(
                        datetime, INTERVAL utc_offset_minutes MINUTE
                    ) DESC
                    LIMIT %s
                    """,
                    (symbol, cutoff_utc, limit),
                )
                rows = reversed(cursor.fetchall())
                return [
                    {
                        "timestamp_utc": local_datetime.replace(
                            tzinfo=timezone(timedelta(minutes=int(offset_minutes)))
                        ).astimezone(timezone.utc),
                        "open": float(open_price),
                        "high": float(high),
                        "low": float(low),
                        "close": float(close),
                    }
                    for (
                        local_datetime,
                        offset_minutes,
                        open_price,
                        high,
                        low,
                        close,
                    ) in rows
                ]
            finally:
                cursor.close()
        finally:
            connection.close()

    def fetch_prompt_candle_history(
        self,
        symbol: str,
        limit: int,
        cutoff: datetime | None = None,
        source: CandleSource | None = None,
    ) -> list[dict[str, Any]]:
        """Pobiera zamknięte świece M1 wraz z informacją o lukach w sesji.

        Args:
            symbol: Symbol monitorowanego instrumentu.
            limit: Liczba świec od 1 do 1000.
            cutoff: Granica (wyłącznie) ze strefą czasową; brak oznacza teraz.
            source: Broker świec; brak oznacza aktywne źródło obliczeń.

        Returns:
            Świece od najstarszej z cenami jako tekst i flagą ``gap_before``.

        Raises:
            ValueError: Gdy instrument, limit lub granica są nieprawidłowe.
            mysql.connector.Error: Gdy odczyt bazy danych się nie powiedzie.
        """
        if not is_monitored_product(symbol):
            raise ValueError(f"Instrument {symbol} nie jest skonfigurowany.")
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= 1000
        ):
            raise ValueError("Limit historii musi należeć do zakresu 1-1000.")

        if cutoff is None:
            cutoff_utc = datetime.now(timezone.utc).replace(
                second=0, microsecond=0, tzinfo=None
            )
        else:
            if cutoff.tzinfo is None or cutoff.utcoffset() is None:
                raise ValueError("Granica historii musi zawierać strefę czasową.")
            cutoff_utc = cutoff.astimezone(timezone.utc).replace(
                second=0, microsecond=0, tzinfo=None
            )
        table_name = (source or active_candle_source()).table
        connection = mysql.connector.connect(**self.database_settings)
        try:
            cursor = connection.cursor()
            try:
                cursor.execute(
                    f"""
                    SELECT datetime, utc_offset_minutes, open, high, low, close
                    FROM {table_name}
                    WHERE symbol = %s
                        AND DATE_SUB(
                            datetime, INTERVAL utc_offset_minutes MINUTE
                        ) < %s
                    ORDER BY DATE_SUB(
                        datetime, INTERVAL utc_offset_minutes MINUTE
                    ) DESC
                    LIMIT %s
                    """,
                    (symbol, cutoff_utc, limit),
                )
                rows = list(reversed(cursor.fetchall()))
            finally:
                cursor.close()
        finally:
            connection.close()

        candles: list[dict[str, Any]] = []
        previous_timestamp: datetime | None = None
        for (
            local_datetime,
            offset_minutes,
            open_price,
            high,
            low,
            close,
        ) in rows:
            timestamp_utc = local_datetime.replace(
                tzinfo=timezone(timedelta(minutes=int(offset_minutes)))
            ).astimezone(timezone.utc)
            gap_before = False
            if previous_timestamp is not None:
                missing_minute = previous_timestamp + timedelta(minutes=1)
                while missing_minute < timestamp_utc:
                    if self._is_market_open(symbol, missing_minute):
                        gap_before = True
                        break
                    missing_minute += timedelta(minutes=1)
            candles.append(
                {
                    "timestamp_utc": int(timestamp_utc.timestamp()),
                    "open": format(Decimal(str(open_price)).normalize(), "f"),
                    "high": format(Decimal(str(high)).normalize(), "f"),
                    "low": format(Decimal(str(low)).normalize(), "f"),
                    "close": format(Decimal(str(close)).normalize(), "f"),
                    "gap_before": gap_before,
                }
            )
            previous_timestamp = timestamp_utc
        return candles

    def fetch_ibkr_spread(
        self,
        symbol: str,
        source_timestamp: int | None,
        source: CandleSource = CandleSource.IBKR,
    ) -> Decimal | None:
        """Pobiera spread ask-bid dokładnie ze świecy źródłowej sygnału.

        Args:
            symbol: Symbol instrumentu zapisany przy sygnale.
            source_timestamp: Epoka UTC otwarcia świecy M1.
            source: Broker, z którego świec liczony jest spread.

        Returns:
            Spread jako Decimal lub None, gdy świecy albo kwotowań brak.

        Raises:
            ValueError: Gdy czas jest nieprawidłowy albo świeca nie jest unikalna.
            mysql.connector.Error: Gdy odczyt bazy danych się nie powiedzie.
        """
        if source_timestamp is None:
            return None
        connection = mysql.connector.connect(**self.database_settings)
        try:
            cursor = connection.cursor()
            try:
                return self._fetch_ibkr_spread_from_cursor(
                    cursor, symbol, source_timestamp, source
                )
            finally:
                cursor.close()
        finally:
            connection.close()

    @staticmethod
    def _fetch_ibkr_spread_from_cursor(
        cursor: mysql.connector.cursor.MySQLCursor,
        symbol: str,
        source_timestamp: int | None,
        source: CandleSource = CandleSource.IBKR,
    ) -> Decimal | None:
        """Pobiera ask-bid dokładnie z zamkniętej świecy wskazanej przez epokę.

        Args:
            cursor: Otwarty kursor bazy.
            symbol: Symbol instrumentu.
            source_timestamp: Epoka UTC otwarcia świecy M1.
            source: Broker świec (domyślnie IBKR).

        Returns:
            Spread lub None, gdy brak świecy albo kwotowań.

        Raises:
            ValueError: Gdy czas, świeca lub kwotowania są nieprawidłowe.
        """
        if source_timestamp is None:
            return None
        if (
            isinstance(source_timestamp, bool)
            or not isinstance(source_timestamp, int)
            or source_timestamp < 0
        ):
            raise ValueError("Czas źródłowej świecy IBKR jest nieprawidłowy.")

        try:
            source_datetime_utc = datetime.fromtimestamp(
                source_timestamp, timezone.utc
            ).replace(tzinfo=None)
        except (OverflowError, OSError, ValueError) as error:
            raise ValueError(
                "Czas źródłowej świecy IBKR jest poza obsługiwanym zakresem."
            ) from error
        cursor.execute(
            f"""
            SELECT bid, ask
            FROM {source.table}
            WHERE symbol = %s
                AND DATE_SUB(
                    datetime, INTERVAL utc_offset_minutes MINUTE
                ) = %s
            LIMIT 2
            """,
            (symbol, source_datetime_utc),
        )
        rows = cursor.fetchall()
        if not rows:
            return None
        if len(rows) != 1:
            raise ValueError("Świeca źródłowa IBKR nie jest unikalna.")
        bid, ask = rows[0]
        if bid is None or ask is None:
            return None

        spread = Decimal(str(ask)) - Decimal(str(bid))
        if not spread.is_finite() or spread < 0:
            raise ValueError("Kwotowania bid/ask świecy IBKR są nieprawidłowe.")
        return spread

    def has_algorithm_evaluation(
        self, product: str, algorithm_name: str, source_timestamp: int
    ) -> bool:
        """Sprawdza, czy świeca została już oceniona.

        Args:
            product: Symbol produktu zapisany w bazie.
            algorithm_name: Nazwa strategii.
            source_timestamp: Epoka UTC otwarcia ocenianej świecy.

        Returns:
            ``True`` dla znacznika ewaluacji albo starszego zapisu sygnału.
        """
        connection = mysql.connector.connect(**self.database_settings)
        try:
            cursor = connection.cursor()
            try:
                cursor.execute(
                    """
                    SELECT 1
                    FROM (
                        SELECT 1
                        FROM algorithm_evaluations
                        WHERE product = %s AND algorithm_name = %s
                            AND source_timestamp = %s
                        UNION ALL
                        SELECT 1
                        FROM signals
                        WHERE product = %s AND algorithm_name = %s
                            AND source_timestamp = %s
                    ) AS existing_evaluation
                    LIMIT 1
                    """,
                    (
                        product,
                        algorithm_name,
                        source_timestamp,
                        product,
                        algorithm_name,
                        source_timestamp,
                    ),
                )
                return cursor.fetchone() is not None
            finally:
                cursor.close()
        finally:
            connection.close()

    def fetch_recent_algorithm_signal_timestamp(
        self,
        product: str,
        algorithm_name: str,
        source_timestamp: int,
        lookback_seconds: int,
    ) -> int | None:
        """Pobiera czas ostatniego LONG/SHORT w podanym oknie cooldownu.

        Args:
            product: Symbol produktu zapisany w bazie.
            algorithm_name: Nazwa strategii, której sygnały są sprawdzane.
            source_timestamp: Epoka UTC otwarcia bieżącej świecy.
            lookback_seconds: Długość okna w sekundach.

        Returns:
            Epokę otwarcia ostatniej świecy z sygnałem LONG/SHORT albo None.

        Raises:
            ValueError: Gdy czas lub długość okna są nieprawidłowe.
            mysql.connector.Error: Gdy zapytanie do bazy się nie powiedzie.
        """
        if (
            isinstance(source_timestamp, bool)
            or not isinstance(source_timestamp, int)
            or source_timestamp < 0
        ):
            raise ValueError("Czas otwarcia świecy musi być nieujemną epoką.")
        if (
            isinstance(lookback_seconds, bool)
            or not isinstance(lookback_seconds, int)
            or lookback_seconds < 1
        ):
            raise ValueError("Okno cooldownu musi być dodatnią liczbą sekund.")

        connection = mysql.connector.connect(**self.database_settings)
        try:
            cursor = connection.cursor()
            try:
                cursor.execute(
                    """
                    SELECT MAX(source_timestamp)
                    FROM signals
                    WHERE product = %s
                        AND algorithm_name = %s
                        AND `signal` IN ('long', 'short')
                        AND source_timestamp >= %s
                        AND source_timestamp < %s
                    """,
                    (
                        product,
                        algorithm_name,
                        source_timestamp - lookback_seconds,
                        source_timestamp,
                    ),
                )
                row = cursor.fetchone()
                if row is None or row[0] is None:
                    return None
                return int(row[0])
            finally:
                cursor.close()
        finally:
            connection.close()

    @staticmethod
    def _require_last_inserted_id(
        cursor: mysql.connector.cursor.MySQLCursor,
        record_name: str,
    ) -> int:
        """Zwraca dodatni identyfikator ostatniego zapisanego rekordu.

        Args:
            cursor: Kursor MySQL, którym zapisano rekord.
            record_name: Nazwa rekordu używana w komunikacie błędu.

        Returns:
            Dodatni identyfikator nadany przez bazę danych.

        Raises:
            mysql.connector.Error: Gdy kursor nie zwróci dodatniego ID.
        """
        inserted_id = cursor.lastrowid
        if (
            isinstance(inserted_id, bool)
            or not isinstance(inserted_id, int)
            or inserted_id <= 0
        ):
            raise mysql.connector.Error(
                f"Nie udało się odczytać poprawnego identyfikatora "
                f"{record_name} po zapisie."
            )
        return inserted_id

    @staticmethod
    def _insert_signal(
        cursor: mysql.connector.cursor.MySQLCursor,
        signal: Signal,
        spread_price: Decimal,
    ) -> bool:
        """Zapisuje sygnał wraz z czasem otwarcia świecy źródłowej.

        Args:
            cursor: Kursor aktywnej transakcji MySQL.
            signal: Sygnał podstawowej strategii EUR/USD.
            spread_price: Spread ask-bid zamkniętej świecy źródłowej.

        Returns:
            True, jeśli zapisano nowy sygnał; w przeciwnym razie False.

        Raises:
            mysql.connector.Error: Gdy zapis się nie powiedzie lub baza nie
                zwróci identyfikatora sygnału.
        """
        signal_payload = signal.to_payload()
        local_signal_time = signal.timestamp.astimezone(
            WARSAW_TIME_ZONE
        ).replace(tzinfo=None)
        source_timestamp = int(
            (signal.timestamp.astimezone(timezone.utc) - timedelta(minutes=1))
            .timestamp()
        )
        cursor.execute(
            """
            INSERT INTO signals
                (`datetime`, product, price, `signal`, algorithm_name,
                 ai_decision, transaction_id, candles_count, signal_parameters,
                 source_timestamp)
            VALUES (%s, %s, %s, %s, %s, NULL, NULL, %s, %s, %s)
            ON DUPLICATE KEY UPDATE id = id
            """,
            (
                local_signal_time,
                "EUR/USD",
                Decimal(str(signal_payload["price"])),
                signal.direction.lower(),
                STRATEGY_NAME,
                signal.candles_count,
                json.dumps(
                    signal_payload, allow_nan=False, separators=(",", ":")
                ),
                source_timestamp,
            ),
        )
        if cursor.rowcount != 1:
            return False
        signal_id = MarketDataRepository._require_last_inserted_id(
            cursor, "sygnału"
        )
        cursor.execute(
            """
            INSERT INTO signal_potention (signal_id, average_spread)
            VALUES (%s, %s)
            """,
            (
                signal_id,
                spread_price,
            ),
        )
        return True

    def _insert_grok45_signal(
        self,
        cursor: mysql.connector.cursor.MySQLCursor,
        signal: Grok45SignalRecord,
        algorithm_name: str = GROK45_V2_STRATEGY_NAME,
        spread_price: Decimal | None = None,
    ) -> bool:
        """Dodaje nowy sygnał Grok do bieżącej transakcji, pomijając duplikaty."""
        signal_timestamp = datetime.fromtimestamp(
            signal.timestamp, timezone.utc
        )
        close_timestamp = signal_timestamp + timedelta(minutes=1)
        local_signal_time = close_timestamp.astimezone(
            WARSAW_TIME_ZONE
        ).replace(tzinfo=None)
        signal_parameters = json.dumps(
            {
                "instrument": signal.instrument,
                "price": float(signal.price),
                "timestamp": int(close_timestamp.timestamp()),
                "signal": signal.signal,
                "parameters": signal.parameters,
            },
            allow_nan=False,
            separators=(",", ":"),
        )
        cursor.execute(
            "INSERT IGNORE INTO products (symbol) VALUES (%s)",
            (signal.instrument,),
        )
        utc_signal_time = signal_timestamp.replace(tzinfo=None)
        cursor.execute(
            f"""
            SELECT COUNT(*)
            FROM (
                SELECT 1
                FROM {active_candle_source().table}
                WHERE symbol = %s
                    AND DATE_SUB(
                        datetime, INTERVAL utc_offset_minutes MINUTE
                    ) <= %s
                ORDER BY DATE_SUB(
                    datetime, INTERVAL utc_offset_minutes MINUTE
                ) DESC
                LIMIT %s
            ) AS recent_candles
            """,
            (signal.instrument, utc_signal_time, GROK45_ANALYSIS_WINDOW),
        )
        candles_count = cursor.fetchone()[0]
        cursor.execute(
            """
            INSERT INTO signals
                (`datetime`, product, price, `signal`, algorithm_name,
                 ai_decision, transaction_id, candles_count,
                 signal_parameters, source_timestamp)
            VALUES (%s, %s, %s, %s, %s, NULL, NULL, %s, %s, %s)
            ON DUPLICATE KEY UPDATE id = id
            """,
            (
                local_signal_time,
                signal.instrument,
                signal.price,
                signal.signal.lower(),
                algorithm_name,
                candles_count,
                signal_parameters,
                signal.timestamp,
            ),
        )
        signal_was_inserted = cursor.rowcount == 1
        if signal_was_inserted:
            signal_id = self._require_last_inserted_id(cursor, "sygnału")
            if spread_price is None:
                spread_price = self._fetch_ibkr_spread_from_cursor(
                    cursor,
                    signal.instrument, signal.timestamp,
                    active_candle_source(),
                )
            if spread_price is None:
                raise ValueError(
                    "Nie można zapisać sygnału bez spreadu ask-bid świecy IBKR."
                )
            cursor.execute(
                """
                INSERT INTO signal_potention (signal_id, average_spread)
                VALUES (%s, %s)
                """,
                (
                    signal_id,
                    spread_price,
                ),
            )
        return signal_was_inserted

    def save_algorithm_signal(
        self,
        product: str,
        algorithm_name: str,
        signal: dict[str, object],
        candles_count: int,
        *,
        record_evaluation: bool = False,
        save_signal: bool = True,
        save_none_signal: bool = False,
        save_signal_potential: bool = True,
        enqueue_notification: bool = True,
    ) -> bool:
        """Zapisuje pojedynczy wynik strategii przez zapis grupowy.

        Args:
            product: Symbol produktu zapisany w bazie.
            algorithm_name: Nazwa strategii.
            signal: Wynik strategii z parametrami JSON i czasem świecy.
            candles_count: Liczba świec wykorzystanych do analizy.
            record_evaluation: Czy trwale oznaczyć świecę jako ocenioną.
            save_signal: Czy zapisać rekord również w tabeli ``signals``.
            save_none_signal: Czy zapisać ``NONE`` zamiast tylko ewaluacji.
            save_signal_potential: Czy zapisać potencjał, jeśli dostępny jest
                spread z cen bid i ask świecy źródłowej.
            enqueue_notification: Czy po nowym zapisie przygotować dźwięk.

        Returns:
            ``True`` tylko wtedy, gdy powstał nowy rekord w ``signals``.

        Raises:
            ValueError: Gdy wynik lub wymagany sposób zapisu jest nieprawidłowy.
            RuntimeError: Gdy zapis spójnego outboxa nie powiedzie się logicznie.
            mysql.connector.Error: Gdy zapis do bazy się nie powiedzie.
        """
        candle_open_epoch = signal.get("candle_open_epoch")
        if candle_open_epoch is None:
            raise ValueError("Sygnał nie zawiera czasu otwarcia świecy.")
        return self.save_algorithm_signals(
            product,
            algorithm_name,
            [signal],
            candles_count,
            source_timestamp=int(candle_open_epoch),
            record_evaluation=record_evaluation,
            save_signal=save_signal,
            save_none_signal=save_none_signal,
            save_signal_potential=save_signal_potential,
            enqueue_notification=enqueue_notification,
        )

    def save_algorithm_signals(
        self,
        product: str,
        algorithm_name: str,
        signals: list[dict[str, object]],
        candles_count: int,
        *,
        source_timestamp: int,
        record_evaluation: bool = True,
        save_signal: bool = True,
        save_none_signal: bool = False,
        save_signal_potential: bool = True,
        enqueue_notification: bool = True,
    ) -> bool:
        """Zapisuje jedną ewaluację i wszystkie jej sygnały atomowo.

        Args:
            product: Symbol produktu zapisany w bazie.
            algorithm_name: Nazwa strategii.
            signals: Sygnały z tej samej świecy; lista może być pusta.
            candles_count: Liczba świec wykorzystanych do analizy.
            source_timestamp: Epoka UTC otwarcia ocenianej świecy.
            record_evaluation: Czy trwale oznaczyć świecę jako ocenioną.
            save_signal: Czy zapisać sygnały w tabeli ``signals``.
            save_none_signal: Czy zapisać ``NONE`` zamiast tylko ewaluacji.
            save_signal_potential: Czy zapisać potencjał, jeśli dostępny jest
                spread z cen bid i ask świecy źródłowej.
            enqueue_notification: Czy dodać powiadomienie do outboxa.

        Returns:
            ``True`` tylko wtedy, gdy zapisano co najmniej jeden nowy sygnał.

        Raises:
            ValueError: Gdy wynik lub sposób zapisu jest nieprawidłowy.
            RuntimeError: Gdy zapis spójnego outboxa nie powiedzie się logicznie.
            mysql.connector.Error: Gdy zapis do bazy się nie powiedzie.
        """
        if algorithm_name == HUMAN_SIMPLE_V1_STRATEGY_NAME:
            raise ValueError(
                "Algorytm human/simpleStrategyV1 jest nieaktywny "
                "i nie może zapisywać nowych danych."
            )
        if isinstance(source_timestamp, bool) or not isinstance(
            source_timestamp, int
        ):
            raise ValueError("Czas otwarcia świecy musi być epoką całkowitą.")
        if not record_evaluation and not save_signal:
            raise ValueError("Nie można pominąć sygnału bez zapisu ewaluacji.")

        prepared_signals = []
        for signal in signals:
            direction = str(signal.get("signal", "")).upper()
            if direction not in {"LONG", "SHORT", "NONE"}:
                raise ValueError("Sygnał musi mieć wartość LONG, SHORT albo NONE.")
            if direction == "NONE" and not save_none_signal:
                continue
            price = signal.get("price")
            candle_open_epoch = signal.get("candle_open_epoch")
            close_time_value = signal.get("timestamp")
            parameters = signal.get("signal_parameters")
            if (
                price is None
                or candle_open_epoch is None
                or int(candle_open_epoch) != source_timestamp
                or not isinstance(close_time_value, str)
                or not isinstance(parameters, dict)
            ):
                raise ValueError("Sygnał nie zawiera wymaganych pól do zapisu.")
            close_time = datetime.fromisoformat(
                close_time_value.replace("Z", "+00:00")
            )
            if close_time.tzinfo is None or close_time.utcoffset() is None:
                raise ValueError("Czas sygnału musi zawierać strefę czasową.")
            prepared_signals.append(
                (
                    direction,
                    close_time.astimezone(WARSAW_TIME_ZONE).replace(tzinfo=None),
                    Decimal(str(price)),
                    json.dumps(
                        parameters,
                        ensure_ascii=False,
                        allow_nan=False,
                        separators=(",", ":"),
                    ),
                )
            )

        evaluation_direction = (
            prepared_signals[0][0].lower() if prepared_signals else "none"
        )
        connection = mysql.connector.connect(**self.database_settings)
        cursor = None
        try:
            cursor = connection.cursor()
            evaluation_id = None
            if record_evaluation:
                cursor.execute(
                    """
                    INSERT IGNORE INTO algorithm_evaluations
                        (product, algorithm_name, source_timestamp, `signal`)
                    VALUES (%s, %s, %s, %s)
                    """,
                    (
                        product,
                        algorithm_name,
                        source_timestamp,
                        evaluation_direction,
                    ),
                )
                if cursor.rowcount != 1:
                    connection.commit()
                    return False
                evaluation_id = self._require_last_inserted_id(
                    cursor, "ewaluacji"
                )

            inserted = False
            if save_signal:
                for direction, local_close_time, price, parameters in prepared_signals:
                    if direction == "NONE" and not save_none_signal:
                        continue
                    cursor.execute(
                        """
                        INSERT IGNORE INTO signals
                            (`datetime`, product, price, `signal`, algorithm_name,
                             ai_decision, transaction_id, candles_count,
                             signal_parameters, source_timestamp)
                        VALUES (%s, %s, %s, %s, %s, NULL, NULL, %s, %s, %s)
                        """,
                        (
                            local_close_time,
                            product,
                            price,
                            direction.lower(),
                            algorithm_name,
                            max(0, int(candles_count)),
                            parameters,
                            source_timestamp,
                        ),
                    )
                    signal_inserted = cursor.rowcount == 1
                    inserted = inserted or signal_inserted
                    if (
                        signal_inserted
                        and save_signal_potential
                        and direction != "NONE"
                    ):
                        signal_id = self._require_last_inserted_id(
                            cursor, "sygnału"
                        )
                        potential_spread = self._fetch_ibkr_spread_from_cursor(
                            cursor, product, source_timestamp,
                            active_candle_source(),
                        )
                        if potential_spread is None:
                            if (
                                algorithm_name
                                in HUMAN_REFERENCE_STRATEGY_NAMES
                            ):
                                continue
                            raise ValueError(
                                "Nie można zapisać potencjału bez spreadu ask-bid "
                                "świecy źródłowej IBKR."
                            )
                        cursor.execute(
                            """
                            INSERT INTO signal_potention (signal_id, average_spread)
                            VALUES (%s, %s)
                            """,
                            (signal_id, potential_spread),
                        )
            if (
                inserted
                and evaluation_id is not None
                and enqueue_notification
                and any(
                    direction in {"LONG", "SHORT"}
                    for direction, *_ in prepared_signals
                )
            ):
                cursor.execute(
                    """
                    UPDATE algorithm_evaluations
                    SET notification_pending = TRUE
                    WHERE id = %s
                    """,
                    (evaluation_id,),
                )
                if cursor.rowcount != 1:
                    connection.rollback()
                    raise RuntimeError(
                        "Nie udało się dodać powiadomienia do outboxa."
                    )
            connection.commit()
            return inserted
        except mysql.connector.Error:
            connection.rollback()
            raise
        except ValueError:
            connection.rollback()
            raise
        finally:
            if cursor is not None:
                cursor.close()
            connection.close()

    def fetch_usdmxn_notification_ids(self, limit: int) -> list[int]:
        """Pobiera oczekujące dźwięki dla wszystkich strategii USD/MXN.

        Args:
            limit: Maksymalna liczba zwracanych identyfikatorów.

        Returns:
            Identyfikatory oczekujące na odtworzenie, w kolejności rosnącej.

        Raises:
            ValueError: Gdy limit nie jest dodatnią liczbą całkowitą.
            mysql.connector.Error: Gdy odczyt bazy się nie powiedzie.
        """
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            raise ValueError("Limit powiadomień musi być dodatnią liczbą całkowitą.")
        connection = mysql.connector.connect(**self.database_settings)
        try:
            cursor = connection.cursor()
            try:
                cursor.execute(
                    """
                    SELECT id
                    FROM algorithm_evaluations
                    WHERE product = %s AND notification_pending = TRUE
                    ORDER BY id ASC
                    LIMIT %s
                    """,
                    (USDMXN_DATABASE_SYMBOL, limit),
                )
                return [int(row[0]) for row in cursor.fetchall()]
            finally:
                cursor.close()
        finally:
            connection.close()

    def acknowledge_usdmxn_notification(self, notification_id: int) -> bool:
        """Potwierdza dźwięk dowolnej strategii USD/MXN i obsługuje retry.

        Args:
            notification_id: Identyfikator odebranego zdarzenia outboxa.

        Returns:
            ``True`` dla istniejącego zdarzenia, także już potwierdzonego.

        Raises:
            ValueError: Gdy identyfikator nie jest dodatnią liczbą całkowitą.
            mysql.connector.Error: Gdy aktualizacja bazy się nie powiedzie.
        """
        if (
            isinstance(notification_id, bool)
            or not isinstance(notification_id, int)
            or notification_id < 1
        ):
            raise ValueError("Identyfikator powiadomienia musi być dodatni.")
        connection = mysql.connector.connect(**self.database_settings)
        try:
            cursor = connection.cursor()
            try:
                cursor.execute(
                    """
                    UPDATE algorithm_evaluations
                    SET notification_pending = FALSE
                    WHERE id = %s AND product = %s
                        AND notification_pending = TRUE
                    """,
                    (notification_id, USDMXN_DATABASE_SYMBOL),
                )
                acknowledged = cursor.rowcount == 1
                if not acknowledged:
                    cursor.execute(
                        """
                        SELECT 1
                        FROM algorithm_evaluations
                        WHERE id = %s AND product = %s
                        LIMIT 1
                        """,
                        (notification_id, USDMXN_DATABASE_SYMBOL),
                    )
                    acknowledged = cursor.fetchone() is not None
                connection.commit()
                return acknowledged
            finally:
                cursor.close()
        except mysql.connector.Error:
            connection.rollback()
            raise
        finally:
            connection.close()

    def fetch_usdjpy_notification_ids(self, limit: int) -> list[int]:
        """Pobiera oczekujące powiadomienia dla wszystkich strategii USD/JPY."""
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            raise ValueError("Limit powiadomień musi być dodatnią liczbą całkowitą.")
        connection = mysql.connector.connect(**self.database_settings)
        try:
            cursor = connection.cursor()
            try:
                cursor.execute(
                    """
                    SELECT id
                    FROM algorithm_evaluations
                    WHERE product = %s AND notification_pending = TRUE
                    ORDER BY id ASC
                    LIMIT %s
                    """,
                    (USDJPY_DATABASE_SYMBOL, limit),
                )
                return [int(row[0]) for row in cursor.fetchall()]
            finally:
                cursor.close()
        finally:
            connection.close()

    def acknowledge_usdjpy_notification(self, notification_id: int) -> bool:
        """Potwierdza odtworzenie i umożliwia ponowienie po błędzie dźwięku."""
        if (
            isinstance(notification_id, bool)
            or not isinstance(notification_id, int)
            or notification_id < 1
        ):
            raise ValueError("Identyfikator powiadomienia musi być dodatni.")
        connection = mysql.connector.connect(**self.database_settings)
        try:
            cursor = connection.cursor()
            try:
                cursor.execute(
                    """
                    UPDATE algorithm_evaluations
                    SET notification_pending = FALSE
                    WHERE id = %s AND product = %s
                        AND notification_pending = TRUE
                    """,
                    (notification_id, USDJPY_DATABASE_SYMBOL),
                )
                acknowledged = cursor.rowcount == 1
                if not acknowledged:
                    cursor.execute(
                        """
                        SELECT 1
                        FROM algorithm_evaluations
                        WHERE id = %s AND product = %s
                        LIMIT 1
                        """,
                        (notification_id, USDJPY_DATABASE_SYMBOL),
                    )
                    acknowledged = cursor.fetchone() is not None
                connection.commit()
                return acknowledged
            finally:
                cursor.close()
        except mysql.connector.Error:
            connection.rollback()
            raise
        finally:
            connection.close()

    def save_grok45_signal(self, signal: Grok45SignalRecord) -> bool:
        """Zapisuje sygnał C++ Grok-45 i pomija duplikaty tej samej świecy."""
        connection = mysql.connector.connect(**self.database_settings)
        cursor = None
        try:
            cursor = connection.cursor()
            signal_was_saved = self._insert_grok45_signal(
                cursor, signal, algorithm_name=GROK45_CPP_STRATEGY_NAME
            )
            if signal_was_saved:
                self.signal_potential_calculator.update_pending(
                    cursor, {signal.instrument}
                )
            connection.commit()
            return signal_was_saved
        except mysql.connector.Error:
            connection.rollback()
            raise
        finally:
            if cursor is not None:
                cursor.close()
            connection.close()

    def fetch_missing_candle_times(
        self, symbol: str, limit: int
    ) -> tuple[bool, list[str], int]:
        """Rejestruje wszystkie znalezione luki i zwraca najnowsze do uzupełnienia."""
        connection = mysql.connector.connect(**self.database_settings)
        try:
            cursor = connection.cursor()
            try:
                cursor.execute(
                    """
                    SELECT datetime, utc_offset_minutes
                    FROM candles
                    WHERE symbol = %s
                    ORDER BY datetime DESC, utc_offset_minutes DESC
                    """,
                    (symbol,),
                )
                stored_times = {
                    candle_datetime.replace(
                        tzinfo=timezone(timedelta(minutes=offset_minutes))
                    ).astimezone(timezone.utc)
                    for candle_datetime, offset_minutes in cursor.fetchall()
                }
            finally:
                cursor.close()
        finally:
            connection.close()

        if not stored_times:
            return False, [], 0

        latest_closed_minute = (
            datetime.now(timezone.utc).replace(second=0, microsecond=0)
            - timedelta(minutes=1)
        )
        upper_bound = latest_closed_minute
        missing_times = []
        for stored_time in sorted(stored_times, reverse=True):
            if stored_time > latest_closed_minute:
                continue
            current_minute = upper_bound
            while current_minute > stored_time:
                if (
                    current_minute not in stored_times
                    and self._is_market_open(symbol, current_minute)
                ):
                    missing_times.append(current_minute)
                current_minute -= timedelta(minutes=1)
            upper_bound = stored_time - timedelta(minutes=1)

        if missing_times:
            connection = mysql.connector.connect(**self.database_settings)
            try:
                cursor = connection.cursor()
                try:
                    self._upsert_candle_gaps(cursor, symbol, missing_times)
                    connection.commit()
                finally:
                    cursor.close()
            except mysql.connector.Error:
                connection.rollback()
                raise
            finally:
                connection.close()

        total_missing_count = len(missing_times)
        latest_missing_times = missing_times[:limit]
        latest_missing_times.reverse()
        return (
            True,
            [
                _format_api_timestamp(missing_time)
                for missing_time in latest_missing_times
            ],
            total_missing_count,
        )

    @staticmethod
    def _is_market_open(symbol: str, utc_time: datetime) -> bool:
        """Stosuje harmonogram przypisany do produktu zamiast kalendarza Forex."""
        return is_market_open(symbol, utc_time)

    def retry_fetch_missing_candles(
        self,
        symbol: str,
        limit: int = 50,
        max_retries: int = 3,
        retry_delay_seconds: int = 2,
    ) -> tuple[bool, list[str], int]:
        """
        Backend
        Pobiera brakujące świece z automatycznym retry.
        Zwraca tuple (has_missing, missing_times, total_count) z próbami ponowienia.
        """
        last_error = None
        for attempt in range(max_retries):
            try:
                has_missing, missing_times, total_count = self.fetch_missing_candle_times(
                    symbol, limit
                )
                if has_missing and missing_times:
                    print(
                        f"[Retry] {symbol}: próba {attempt + 1}/{max_retries} - "
                        f"znaleziono {len(missing_times)} brakujących świec"
                    )
                    return has_missing, missing_times, total_count
                else:
                    return False, [], 0
            except mysql.connector.Error as error:
                last_error = error
                if attempt < max_retries - 1:
                    print(
                        f"[Retry] {symbol}: błąd połączenia na próbie {attempt + 1}/{max_retries}. "
                        f"Czekam {retry_delay_seconds}s przed ponowną próbą: {error}"
                    )
                    # Sygnał dźwiękowy dla błędu połączenia
                    Thread(
                        target=play_alert,
                        kwargs={"number_of_beeps": 4, "frequency": 1500},
                        daemon=True,
                    ).start()
                    time.sleep(retry_delay_seconds)
                else:
                    logger.error(
                        "[Retry] %s: nie udało się po %s próbach: %s",
                        symbol,
                        max_retries,
                        error,
                    )
        
        # Zwracamy ostatni błąd lub pusty wynik
        if last_error:
            raise last_error
        return False, [], 0

    def fetch_candle_page(
        self, page: int
    ) -> tuple[list[tuple[str, ...]], bool]:
        """Pobiera 20 świec od najnowszych i sygnalizuje, czy istnieje kolejna strona."""
        return self._fetch_candle_page_from_table(page, "candles")

    def fetch_ibkr_candle_page(
        self, page: int
    ) -> tuple[list[tuple[str, ...]], bool]:
        """Pobiera 20 najnowszych świec IBKR wraz z kwotowaniami bid/ask."""
        return self._fetch_candle_page_from_table(
            page, "candles_IBKR", include_quotes=True
        )

    def fetch_ctrader_candle_filter_options(
        self,
    ) -> list[tuple[str, str]]:
        """Pobiera pary instrument–interwał zapisane wyłącznie w cTrader.

        Returns:
            Lista unikalnych par symbolu i interwału.

        Raises:
            mysql.connector.Error: Gdy MySQL nie może odczytać tabeli cTrader.
        """
        connection = mysql.connector.connect(**self.database_settings)
        try:
            cursor = connection.cursor()
            try:
                cursor.execute(
                    """
                    SELECT DISTINCT symbol, timeframe
                    FROM candles_cTrader
                    ORDER BY symbol ASC, timeframe ASC
                    """
                )
                return [
                    (symbol, timeframe)
                    for symbol, timeframe in cursor.fetchall()
                ]
            finally:
                cursor.close()
        finally:
            connection.close()

    def fetch_ctrader_candle_page(
        self,
        page: int,
        symbol: str | None = None,
        timeframe: str | None = None,
    ) -> tuple[list[tuple[str, ...]], bool]:
        """Pobiera stronę świec cTrader z opcjonalnymi filtrami.

        Args:
            page: Numer strony liczony od zera.
            symbol: Symbol instrumentu albo None dla wszystkich instrumentów.
            timeframe: Interwał albo None dla wszystkich interwałów.

        Returns:
            Wiersze TSV gotowe do wysłania klientowi oraz flaga kolejnej strony.

        Raises:
            mysql.connector.Error: Gdy MySQL nie może odczytać tabeli cTrader.
        """
        page_size = 20
        offset = page * page_size
        conditions = []
        parameters: list[object] = []
        if symbol is not None:
            conditions.append("symbol = %s")
            parameters.append(symbol)
        if timeframe is not None:
            conditions.append("timeframe = %s")
            parameters.append(timeframe)
        where_clause = (
            "WHERE " + " AND ".join(conditions) if conditions else ""
        )
        parameters.extend((page_size + 1, offset))

        connection = mysql.connector.connect(**self.database_settings)
        try:
            cursor = connection.cursor()
            try:
                cursor.execute(
                    f"""
                    SELECT
                        symbol,
                        timeframe,
                        datetime,
                        UNIX_TIMESTAMP(insert_date),
                        CAST(open AS CHAR),
                        CAST(high AS CHAR),
                        CAST(low AS CHAR),
                        CAST(close AS CHAR),
                        CAST(volume AS CHAR),
                        CAST(price_basis AS CHAR),
                        CAST(bid AS CHAR),
                        CAST(ask AS CHAR),
                        environment
                    FROM candles_cTrader
                    {where_clause}
                    ORDER BY
                        TIMESTAMPADD(MINUTE, -utc_offset_minutes, datetime) DESC,
                        symbol ASC,
                        timeframe ASC,
                        environment ASC,
                        price_basis ASC
                    LIMIT %s OFFSET %s
                    """,
                    tuple(parameters),
                )
                rows = cursor.fetchall()
                has_next_page = len(rows) > page_size
                report_rows = []
                for row in rows[:page_size]:
                    (
                        candle_symbol,
                        candle_timeframe,
                        candle_datetime,
                        insert_timestamp,
                        *values,
                    ) = row
                    report_rows.append(
                        (
                            candle_symbol,
                            candle_timeframe,
                            _format_api_timestamp(candle_datetime),
                            _format_warsaw_timestamp_from_unix(insert_timestamp),
                            *("" if value is None else value for value in values),
                        )
                    )
                return report_rows, has_next_page
            finally:
                cursor.close()
        finally:
            connection.close()

    def _fetch_candle_page_from_table(
        self, page: int, table_name: str, include_quotes: bool = False
    ) -> tuple[list[tuple[str, ...]], bool]:
        """Pobiera stronę świec z tabeli wybranej przez wewnętrzny kod."""
        if table_name not in {"candles", "candles_IBKR"}:
            raise ValueError("Nieobsługiwane źródło raportu świec.")
        if include_quotes and table_name != "candles_IBKR":
            raise ValueError("Kwotowania bid/ask dostępne są tylko w tabeli IBKR.")

        page_size = 20
        offset = page * page_size
        quote_columns = (
            ", CAST(bid AS CHAR), CAST(ask AS CHAR)"
            if include_quotes
            else ""
        )
        connection = mysql.connector.connect(**self.database_settings)
        try:
            cursor = connection.cursor()
            try:
                cursor.execute(
                    f"""
                    SELECT
                        symbol,
                        datetime,
                        UNIX_TIMESTAMP(insert_date),
                        CAST(open AS CHAR),
                        CAST(high AS CHAR),
                        CAST(low AS CHAR),
                        CAST(close AS CHAR),
                        CAST(volume AS CHAR){quote_columns}
                    FROM {table_name}
                    ORDER BY datetime DESC, symbol ASC, utc_offset_minutes DESC
                    LIMIT %s OFFSET %s
                    """.format(
                        table_name=table_name,
                        quote_columns=quote_columns,
                    ),
                    (page_size + 1, offset),
                )
                rows = cursor.fetchall()
                has_next_page = len(rows) > page_size
                page_rows = rows[:page_size]
                report_rows = []
                for row in page_rows:
                    symbol, candle_datetime, insert_timestamp, *values = row
                    report_rows.append(
                        (
                            symbol,
                            _format_api_timestamp(candle_datetime),
                            _format_warsaw_timestamp_from_unix(insert_timestamp),
                            *("" if value is None else value for value in values),
                        )
                    )
                return report_rows, has_next_page
            finally:
                cursor.close()
        finally:
            connection.close()

    def fetch_candle_comparison_instruments(
        self, source_id: str
    ) -> list[str]:
        """Pobiera instrumenty mające co najmniej jedną unikalną parę świec.

        Args:
            source_id: Klucz źródła z katalogu porównań.

        Returns:
            Posortowane symbole dostępne w zestawieniu.

        Raises:
            ValueError: Gdy źródło nie należy do katalogu obsługiwanych źródeł.
            mysql.connector.Error: Gdy odczyt bazy danych się nie powiedzie.
        """
        source = CANDLE_COMPARISON_SOURCES.get(source_id)
        if source is None:
            raise ValueError(f"Nieobsługiwane źródło porównania: {source_id}")

        connection = mysql.connector.connect(**self.database_settings)
        try:
            cursor = connection.cursor()
            try:
                cursor.execute(
                    f"""
                    SELECT DISTINCT available.symbol
                    FROM (
                        SELECT
                            ibkr.symbol,
                            ibkr.datetime,
                            ibkr.utc_offset_minutes
                        FROM candles_IBKR AS ibkr
                        {_candle_comparison_join_clause(source)}
                        WHERE ibkr.utc_offset_minutes BETWEEN -840 AND 840
                        GROUP BY
                            ibkr.symbol,
                            ibkr.datetime,
                            ibkr.utc_offset_minutes
                        HAVING COUNT(comparison.datetime) = 1
                    ) AS available
                    ORDER BY available.symbol ASC
                    """
                )
                return [str(row[0]) for row in cursor.fetchall()]
            finally:
                cursor.close()
        finally:
            connection.close()

    def fetch_candle_comparison_page(
        self, page: int, source_id: str, instrument: str | None = None
    ) -> tuple[list[tuple[str, ...]], bool]:
        """Zwraca stronę najnowszych, unikalnie dopasowanych świec M1.

        Args:
            page: Numer strony raportu liczony od zera.
            source_id: Klucz źródła z katalogu porównań.
            instrument: Opcjonalny symbol ograniczający wyniki.

        Returns:
            Wiersze czasu UTC i różnic IBKR minus wybrane źródło oraz
            informację o kolejnej stronie.

        Raises:
            ValueError: Gdy źródło nie należy do katalogu obsługiwanych źródeł.
            mysql.connector.Error: Gdy odczyt bazy danych się nie powiedzie.
        """
        source = CANDLE_COMPARISON_SOURCES.get(source_id)
        if source is None:
            raise ValueError(f"Nieobsługiwane źródło porównania: {source_id}")

        page_size = 20
        comparison_bid_expression = (
            "MIN(comparison.bid)"
            if source["has_bid_ask"]
            else "NULL"
        )
        comparison_ask_expression = (
            "MIN(comparison.ask)"
            if source["has_bid_ask"]
            else "NULL"
        )
        instrument_filter = (
            "AND ibkr.symbol = %s" if instrument is not None else ""
        )
        query_parameters = tuple(
            ([instrument] if instrument is not None else [])
            + [page_size + 1, page * page_size]
        )
        connection = mysql.connector.connect(**self.database_settings)
        try:
            cursor = connection.cursor()
            try:
                cursor.execute(
                    f"""
                    SELECT
                        matched.symbol,
                        matched.candle_time_utc,
                        matched.open,
                        matched.high,
                        matched.low,
                        matched.close,
                        matched.volume,
                        matched.bid,
                        matched.ask,
                        matched.comparison_open,
                        matched.comparison_high,
                        matched.comparison_low,
                        matched.comparison_close,
                        matched.comparison_volume,
                        matched.comparison_bid,
                        matched.comparison_ask
                    FROM (
                        SELECT
                            ibkr.symbol,
                            ibkr.datetime,
                            ibkr.utc_offset_minutes,
                            DATE_SUB(
                                ibkr.datetime,
                                INTERVAL ibkr.utc_offset_minutes MINUTE
                            ) AS candle_time_utc,
                            ibkr.open,
                            ibkr.high,
                            ibkr.low,
                            ibkr.close,
                            ibkr.volume,
                            ibkr.bid,
                            ibkr.ask,
                            MIN(comparison.open) AS comparison_open,
                            MIN(comparison.high) AS comparison_high,
                            MIN(comparison.low) AS comparison_low,
                            MIN(comparison.close) AS comparison_close,
                            MIN(comparison.volume) AS comparison_volume,
                            {comparison_bid_expression} AS comparison_bid,
                            {comparison_ask_expression} AS comparison_ask
                        FROM candles_IBKR AS ibkr
                        {_candle_comparison_join_clause(source)}
                        WHERE ibkr.utc_offset_minutes BETWEEN -840 AND 840
                            {instrument_filter}
                        GROUP BY
                            ibkr.symbol,
                            ibkr.datetime,
                            ibkr.utc_offset_minutes,
                            ibkr.open,
                            ibkr.high,
                            ibkr.low,
                            ibkr.close,
                            ibkr.volume,
                            ibkr.bid,
                            ibkr.ask
                        HAVING COUNT(comparison.datetime) = 1
                        ORDER BY
                            candle_time_utc DESC,
                            ibkr.symbol ASC,
                            ibkr.datetime DESC,
                            ibkr.utc_offset_minutes DESC
                        LIMIT %s OFFSET %s
                    ) AS matched
                    ORDER BY
                        matched.candle_time_utc DESC,
                        matched.symbol ASC,
                        matched.datetime DESC,
                        matched.utc_offset_minutes DESC
                    """,
                    query_parameters,
                )
                rows = cursor.fetchall()
                has_next_page = len(rows) > page_size
                return [
                    (
                        f"{_format_api_timestamp(candle_time_utc)} UTC",
                        *(
                            _format_candle_difference(
                                ibkr_value, comparison_value
                            )
                            for ibkr_value, comparison_value in (
                                (ibkr_open, comparison_open),
                                (ibkr_high, comparison_high),
                                (ibkr_low, comparison_low),
                                (ibkr_close, comparison_close),
                            )
                        ),
                        (
                            _format_candle_difference(
                                ibkr_volume, comparison_volume
                            )
                            if source["volume_comparable"]
                            else ""
                        ),
                        (
                            _format_candle_spread_difference(
                                ibkr_bid,
                                ibkr_ask,
                                comparison_bid,
                                comparison_ask,
                            )
                            if source["has_bid_ask"]
                            else ""
                        ),
                    )
                    for (
                        _symbol,
                        candle_time_utc,
                        ibkr_open,
                        ibkr_high,
                        ibkr_low,
                        ibkr_close,
                        ibkr_volume,
                        ibkr_bid,
                        ibkr_ask,
                        comparison_open,
                        comparison_high,
                        comparison_low,
                        comparison_close,
                        comparison_volume,
                        comparison_bid,
                        comparison_ask,
                    ) in rows[:page_size]
                ], has_next_page
            finally:
                cursor.close()
        finally:
            connection.close()

    def fetch_filtered_candle_page(
        self, start_date: date, end_date: date, page: int
    ) -> tuple[list[tuple[str, str, str, str, str, str, str | None]], bool]:
        """Pobiera do 10 świec z datami włącznie i zwraca informację o kolejnej stronie."""
        page_size = 10
        offset = page * page_size
        end_exclusive = end_date + timedelta(days=1)
        connection = mysql.connector.connect(**self.database_settings)
        try:
            cursor = connection.cursor()
            try:
                cursor.execute(
                    """
                    SELECT
                        symbol,
                        datetime,
                        CAST(open AS CHAR),
                        CAST(high AS CHAR),
                        CAST(low AS CHAR),
                        CAST(close AS CHAR),
                        CAST(volume AS CHAR)
                    FROM candles
                    WHERE datetime >= %s AND datetime < %s
                    ORDER BY datetime DESC, symbol ASC, utc_offset_minutes DESC
                    LIMIT %s OFFSET %s
                    """,
                    (start_date, end_exclusive, page_size + 1, offset),
                )
                rows = cursor.fetchall()
                has_next_page = len(rows) > page_size
                return [
                    (
                        symbol,
                        _format_api_timestamp(candle_datetime),
                        open_price,
                        high_price,
                        low_price,
                        close_price,
                        volume if volume is not None else "",
                    )
                    for (
                        symbol,
                        candle_datetime,
                        open_price,
                        high_price,
                        low_price,
                        close_price,
                        volume,
                    ) in rows[:page_size]
                ], has_next_page
            finally:
                cursor.close()
        finally:
            connection.close()

    @staticmethod
    def configured_verifier_providers() -> list[tuple[str, str]]:
        """Zwraca dostawców AI z konfiguracji weryfikatora (id i nazwa w UI).

        Returns:
            Lista par (provider_id, nazwa wyświetlana) w kolejności pliku.

        Raises:
            AIVerificationError: Gdy plik konfiguracji jest nieprawidłowy.
        """
        _default, providers, _routes, _rotation = load_verifier_routing_config()
        return [
            (provider_id, str(settings.display_name))
            for provider_id, settings in providers.items()
        ]

    def fetch_verification_prompt_registry(
        self,
    ) -> list[Any]:
        """Pobiera widok algorytm × dostawca AI × wersja promptu.

        Returns:
            Wiersze PromptAssignmentRow z flagą aktywnej wersji pary.
        """
        connection = mysql.connector.connect(**self.database_settings)
        try:
            cursor = connection.cursor()
            try:
                return VerificationPromptStore.fetch_registry(
                    cursor, self.configured_verifier_providers()
                )
            finally:
                cursor.close()
        finally:
            connection.close()

    def fetch_verification_prompt_pair_versions(
        self, algorithm_id: int, provider_id: str
    ) -> Any:
        """Pobiera wersje dostępne dla jednej pary algorytm + dostawca AI.

        Raises:
            ValueError: Gdy dostawca nie występuje w konfiguracji.
            LookupError: Gdy algorytm nie istnieje.
        """
        self._require_known_provider(provider_id)
        connection = mysql.connector.connect(**self.database_settings)
        try:
            cursor = connection.cursor()
            try:
                return VerificationPromptStore.fetch_pair_versions(
                    cursor, algorithm_id, provider_id
                )
            finally:
                cursor.close()
        finally:
            connection.close()

    def fetch_verification_prompt_version_content(
        self, version_id: int
    ) -> str | None:
        """Pobiera pełną, niezmienną treść konkretnej wersji promptu."""
        connection = mysql.connector.connect(**self.database_settings)
        try:
            cursor = connection.cursor()
            try:
                return VerificationPromptStore.fetch_version_content(
                    cursor, version_id
                )
            finally:
                cursor.close()
        finally:
            connection.close()

    def create_verification_prompt_version(
        self,
        base_version_id: int,
        content: str,
        bump: VersionBump,
        algorithm_id: int | None = None,
        provider_id: str | None = None,
    ) -> tuple[int, PromptVersion]:
        """Tworzy nową wersję promptu i opcjonalnie przypisuje ją jednej parze.

        Args:
            base_version_id: Wersja, z której liczony jest nowy numer.
            content: Pełna treść nowej wersji.
            bump: Zmiana podrzędna (minor) albo główna (major).
            algorithm_id: Algorytm pary do przypisania (opcjonalnie).
            provider_id: Dostawca pary do przypisania (opcjonalnie).

        Returns:
            ID nowego rekordu wersji i jej numer.

        Raises:
            ValueError: Gdy dane są niepoprawne lub para jest niekompletna.
            LookupError: Gdy wersja bazowa albo algorytm nie istnieją.
        """
        if (algorithm_id is None) != (provider_id is None):
            raise ValueError("Podaj jednocześnie algorytm i dostawcę AI.")
        if provider_id is not None:
            self._require_known_provider(provider_id)
        connection = mysql.connector.connect(**self.database_settings)
        try:
            cursor = connection.cursor()
            try:
                connection.start_transaction()
                version_id, version = VerificationPromptStore.create_version(
                    cursor, base_version_id, content, bump
                )
                if algorithm_id is not None and provider_id is not None:
                    VerificationPromptStore.assign(
                        cursor, algorithm_id, provider_id, version_id
                    )
                connection.commit()
                return version_id, version
            except Exception:
                connection.rollback()
                raise
            finally:
                cursor.close()
        finally:
            connection.close()

    def assign_verification_prompt_version(
        self, algorithm_id: int, provider_id: str, version_id: int
    ) -> None:
        """Zmienia wersję promptu tylko dla pary algorytm + dostawca AI.

        Raises:
            ValueError: Gdy dostawca nie występuje w konfiguracji.
            LookupError: Gdy algorytm lub wersja nie istnieją.
        """
        self._require_known_provider(provider_id)
        connection = mysql.connector.connect(**self.database_settings)
        try:
            cursor = connection.cursor()
            try:
                connection.start_transaction()
                VerificationPromptStore.assign(
                    cursor, algorithm_id, provider_id, version_id
                )
                connection.commit()
            except Exception:
                connection.rollback()
                raise
            finally:
                cursor.close()
        finally:
            connection.close()

    def assign_verification_prompt_versions(
        self, pairs: list[tuple[int, str]], version_id: int
    ) -> int:
        """Przypisuje jedną wersję wszystkim parom w jednej transakcji.

        Pary są blokowane w stałej kolejności, aby ograniczyć ryzyko zakleszczeń
        przy równoczesnych operacjach obejmujących częściowo te same pozycje.

        Args:
            pairs: Identyfikatory algorytmów i dostawców do zmiany.
            version_id: ID wspólnej wersji promptu.

        Returns:
            Liczba przypisań zatwierdzonych w transakcji.

        Raises:
            ValueError: Gdy lista jest pusta, zawiera duplikaty lub
                nieprawidłowego dostawcę.
            LookupError: Gdy para albo wersja nie istnieje lub nie pasuje.
            mysql.connector.Error: Gdy transakcja MySQL się nie powiedzie.
        """
        if version_id < 1:
            raise ValueError("ID wersji promptu musi być dodatnie.")
        if not pairs:
            raise ValueError("Zaznacz co najmniej jedną parę algorytm + AI.")
        if len(set(pairs)) != len(pairs):
            raise ValueError("Lista par zawiera powtórzone pozycje.")

        ordered_pairs = sorted(pairs)
        for algorithm_id, provider_id in ordered_pairs:
            if algorithm_id < 1 or not provider_id:
                raise ValueError("Dane pary algorytm + AI są nieprawidłowe.")
        provider_ids = sorted(
            {provider_id for _, provider_id in ordered_pairs}
        )
        for provider_id in provider_ids:
            self._require_known_provider(provider_id)

        connection = mysql.connector.connect(**self.database_settings)
        try:
            cursor = connection.cursor()
            try:
                connection.start_transaction()
                for algorithm_id, provider_id in ordered_pairs:
                    VerificationPromptStore.assign(
                        cursor, algorithm_id, provider_id, version_id
                    )
                connection.commit()
                return len(ordered_pairs)
            except Exception:
                connection.rollback()
                raise
            finally:
                cursor.close()
        finally:
            connection.close()

    def _require_known_provider(self, provider_id: str) -> None:
        """Odrzuca identyfikator, którego nie ma w konfiguracji dostawców.

        Raises:
            ValueError: Gdy provider_id jest nieznany.
        """
        known = {pid for pid, _label in self.configured_verifier_providers()}
        if provider_id not in known:
            raise ValueError(f"Nieznany dostawca AI: {provider_id!r}.")

    def fetch_prompt_registry(
        self, prompt_type: Literal["algorithm", "verification"]
    ) -> tuple[list[tuple[Any, ...]], list[int]]:
        """Pobiera algorytmy i listę promptów rejestru promptów algorytmów.

        Rejestr weryfikacji ma osobny model (para algorytm + dostawca +
        wersja) i jest dostępny przez fetch_verification_prompt_registry.

        Raises:
            ValueError: Gdy wskazano rejestr weryfikacji.
        """
        if prompt_type != "algorithm":
            raise ValueError(
                "Rejestr promptów weryfikujących używa wersji i dostawców."
            )
        connection = mysql.connector.connect(**self.database_settings)
        try:
            cursor = connection.cursor()
            try:
                cursor.execute(
                    """
                    SELECT algorithm.id, algorithm.name, algorithm.provider,
                           algorithm.instrument, algorithm.`type`,
                           algorithm.prompt_id
                    FROM algorithms AS algorithm
                    ORDER BY algorithm.id
                    """
                )
                algorithms = cursor.fetchall()
                cursor.execute("SELECT id FROM algorithm_prompts ORDER BY id")
                prompt_ids = [int(row[0]) for row in cursor.fetchall()]
                return algorithms, prompt_ids
            finally:
                cursor.close()
        finally:
            connection.close()

    def fetch_prompt_content(
        self,
        prompt_type: Literal["algorithm", "verification"],
        prompt_id: int,
    ) -> str | None:
        """Pobiera aktualną treść promptu algorytmu.

        Treść promptów weryfikujących jest dostępna wyłącznie według wersji
        (fetch_verification_prompt_version_content).

        Raises:
            ValueError: Gdy wskazano rejestr weryfikacji.
        """
        if prompt_type != "algorithm":
            raise ValueError("Prompt weryfikujący odczytuje się według wersji.")
        table_name = "algorithm_prompts"
        connection = mysql.connector.connect(**self.database_settings)
        try:
            cursor = connection.cursor()
            try:
                cursor.execute(
                    f"SELECT prompt FROM {table_name} WHERE id = %s",
                    (prompt_id,),
                )
                row = cursor.fetchone()
                return None if row is None else str(row[0])
            finally:
                cursor.close()
        finally:
            connection.close()

    def save_prompt_content(
        self,
        prompt_type: Literal["algorithm", "verification"],
        prompt_id: int | None,
        content: str,
    ) -> int:
        """Tworzy prompt albo zapisuje nową, niezmienną wersję promptu algorytmu.

        Prompt weryfikujący można tu wyłącznie utworzyć (wersja 1.0); jego
        kolejne wersje powstają przez create_verification_prompt_version.

        Raises:
            ValueError: Gdy treść jest pusta albo próbowano edytować prompt
                weryfikujący w miejscu.
        """
        if not content.strip():
            raise ValueError("Treść promptu nie może być pusta.")
        is_algorithm_prompt = prompt_type == "algorithm"
        if not is_algorithm_prompt and prompt_id is not None:
            raise ValueError(
                "Prompt weryfikujący nie jest edytowany; dodaj nową wersję."
            )
        prompt_table = (
            "algorithm_prompts" if is_algorithm_prompt else "prompts"
        )
        versions_table = (
            "algorithm_prompt_versions"
            if is_algorithm_prompt
            else "verification_prompt_versions"
        )
        connection = mysql.connector.connect(**self.database_settings)
        try:
            cursor = connection.cursor()
            try:
                connection.start_transaction()
                if prompt_id is None:
                    if is_algorithm_prompt:
                        cursor.execute(
                            f"INSERT INTO {prompt_table} (prompt) VALUES (%s)",
                            (content,),
                        )
                    else:
                        cursor.execute(
                            """
                            INSERT INTO prompts (prompt, used_context,
                                used_parameters, prompt_in_use, used_candles)
                            VALUES (%s, FALSE, FALSE, FALSE, FALSE)
                            """,
                            (content,),
                        )
                    prompt_id = int(cursor.lastrowid)
                    version_number = 1
                else:
                    cursor.execute(
                        f"SELECT id FROM {prompt_table} WHERE id = %s "
                        "FOR UPDATE",
                        (prompt_id,),
                    )
                    if cursor.fetchone() is None:
                        raise LookupError("Nie znaleziono promptu.")
                    cursor.execute(
                        f"SELECT COALESCE(MAX(version_number), 0) + 1 "
                        f"FROM {versions_table} WHERE prompt_id = %s",
                        (prompt_id,),
                    )
                    version_number = int(cursor.fetchone()[0])
                    cursor.execute(
                        f"UPDATE {prompt_table} SET prompt = %s WHERE id = %s",
                        (content, prompt_id),
                    )
                cursor.execute(
                    f"""
                    INSERT INTO {versions_table}
                        (prompt_id, version_number{
                            "" if is_algorithm_prompt
                            else ", major_version, minor_version"
                        }, prompt)
                    VALUES (%s, %s{
                        "" if is_algorithm_prompt else ", 1, 0"
                    }, %s)
                    """,
                    (prompt_id, version_number, content),
                )
                connection.commit()
                return prompt_id
            except Exception:
                connection.rollback()
                raise
            finally:
                cursor.close()
        finally:
            connection.close()

    def transaction_export_service(self) -> TransactionExportService:
        """Tworzy serwis eksportu współdzielący filtry z tabelą transakcji.

        :return: Serwis eksportu PDF i paczki dla LLM.
        """
        return TransactionExportService(
            self.database_settings,
            column_definitions=TRANSACTION_REPORT_COLUMNS,
            static_options=TRANSACTION_REPORT_STATIC_OPTIONS,
            expression_for=_transaction_report_expression,
            legacy_signal_max_id=LEGACY_SIGNAL_MAX_ID,
        )

    def fetch_transaction_report_options(
        self,
    ) -> dict[str, list[tuple[str, str]]]:
        """Pobiera dynamiczne etykiety i wartości filtrów raportu.

        :return: Wartości i etykiety dynamiczne zgrupowane według kolumny.
        :raises mysql.connector.Error: Gdy MySQL nie udostępni opcji.
        """
        connection = mysql.connector.connect(**self.database_settings)
        try:
            cursor = connection.cursor()
            try:
                dynamic_options = {
                    "product": """
                        SELECT DISTINCT s.product
                        FROM signals AS s
                        JOIN `transactions` AS t ON t.signal_id = s.id
                        ORDER BY s.product
                    """,
                    "algorithm_name": """
                        SELECT DISTINCT s.algorithm_name, s.product
                        FROM signals AS s
                        JOIN `transactions` AS t ON t.signal_id = s.id
                        ORDER BY s.algorithm_name
                    """,
                    "ai_name": """
                        SELECT DISTINCT ad.ai_name
                        FROM ai_decisions AS ad
                        ORDER BY ad.ai_name
                    """,
                }
                options: dict[str, list[tuple[str, str]]] = {}
                for column_name, query in dynamic_options.items():
                    cursor.execute(query)
                    rows = cursor.fetchall()
                    if column_name == "algorithm_name":
                        options[column_name] = []
                        for algorithm_name, product in rows:
                            if algorithm_name is None:
                                continue
                            algorithm_name = str(algorithm_name)
                            option = (algorithm_name, algorithm_name)
                            options[column_name].append(option)
                            if product is not None and str(product).strip():
                                option_key = (
                                    "algorithm_name_for_product:"
                                    f"{product}"
                                )
                                options.setdefault(option_key, []).append(
                                    option
                                )
                    else:
                        options[column_name] = [
                            (str(row[0]), str(row[0])) for row in rows
                            if row[0] is not None
                        ]
                # Wersje promptów sortowane liczbowo (1.9 przed 1.10).
                options["verification_prompt_version"] = [
                    (version, version)
                    for version in VerificationPromptStore.fetch_version_options(
                        cursor
                    )
                ]
                cursor.execute(
                    "SELECT DISTINCT verifier_id FROM `transactions` "
                    "WHERE verifier_id IS NOT NULL ORDER BY verifier_id"
                )
                options["verifier_id"] = [
                    (str(row[0]), str(row[0]))
                    for row in cursor.fetchall()
                ]
                options["ai_decision_reason_msg"] = (
                    fetch_reason_symbol_catalog(cursor)
                )
                return options
            finally:
                cursor.close()
        finally:
            connection.close()

    def fetch_transaction_report_page(
        self,
        start_date: date,
        end_date: date,
        page: int,
        columns: list[str],
        filters: dict[str, list[str]],
        candle_minute: int | None = None,
        include_pending_results: bool = False,
        variant: str = ORIGINAL_VARIANT,
        start_time: datetime_time | None = None,
        end_time: datetime_time | None = None,
    ) -> tuple[list[list[str]], list[str], bool, int]:
        """Pobiera stronę transakcji i podsumowanie wszystkich dopasowanych rekordów.

        :param start_date: Początek włącznego zakresu dat sygnału.
        :param end_date: Koniec włącznego zakresu dat sygnału.
        :param start_time: Opcjonalna polska godzina początku każdego dnia,
            porównywana z polem s.datetime bez konwersji strefy.
        :param end_time: Opcjonalna polska godzina końca każdego dnia,
            porównywana z polem s.datetime bez konwersji strefy.
        :param page: Numer strony liczony od zera.
        :param columns: Zaufane klucze wybranych kolumn raportu.
        :param filters: Wybrane wartości filtrów dla kolumn raportu.
        :param candle_minute: Numer świecy używany w kolumnie salda wybranej minuty.
        :param include_pending_results: Gdy False, pomija transakcje, dla których
            wartość sygnału (20 min) nie została jeszcze wyliczona (NULL);
            zero jest prawidłową, wyliczoną wartością i zostaje pokazane.
        :param variant: Wariant TP/SL, z którego pochodzą wartości zależne od TP/SL.
        :return: Wiersze, podsumowanie, informacja o kolejnej stronie i liczba
            stron. Gdy wybrano kolumnę spread, każdy wiersz ma na końcu
            wewnętrzne pole źródła używane przez klienta do podpowiedzi.
        :raises ValueError: Gdy filtr zawiera nieprawidłowy zakres.
        :raises mysql.connector.Error: Gdy odczyt bazy danych się nie powiedzie.
        """
        page_size = 10
        end_exclusive = end_date + timedelta(days=1)
        selected_definitions = [
            dict(TRANSACTION_PAGE_COLUMNS[column_name])
            for column_name in columns
        ]
        for column_name, definition in zip(columns, selected_definitions):
            definition["expression"] = _transaction_report_expression(
                column_name, definition
            )
        has_selected_candle_column = "selected_candle_balance" in columns
        if has_selected_candle_column:
            if (
                not isinstance(candle_minute, int)
                or isinstance(candle_minute, bool)
                or not 1 <= candle_minute <= 60
            ):
                raise ValueError(
                    "Numer świecy musi być liczbą całkowitą od 1 do 60."
                )
            selected_index = columns.index("selected_candle_balance")
            selected_definitions[selected_index]["expression"] = (
                f"p.`saldo{candle_minute}can`"
            )
        elif candle_minute is not None:
            raise ValueError(
                "Numer świecy można podać tylko dla kolumny wybranej minuty."
            )
        filters_without_reasons = {
            column_name: selected_values
            for column_name, selected_values in filters.items()
            if column_name != "ai_decision_reason_msg"
        }
        filter_conditions, filter_values = (
            build_transaction_filter_conditions(
                filters_without_reasons,
                column_definitions=TRANSACTION_PAGE_COLUMNS,
                static_options=TRANSACTION_REPORT_STATIC_OPTIONS,
                expression_for=_transaction_report_expression,
                legacy_signal_max_id=LEGACY_SIGNAL_MAX_ID,
            )
        )
        has_selected_reason_column = "ai_decision_reason_msg" in columns
        has_selected_spread_column = "spread" in columns
        needs_reason_catalog = (
            has_selected_reason_column
            or bool(filters.get("ai_decision_reason_msg"))
        )
        connection = mysql.connector.connect(**self.database_settings)
        try:
            cursor = connection.cursor()
            try:
                reason_catalog = (
                    fetch_reason_symbol_catalog(cursor)
                    if needs_reason_catalog
                    else []
                )
                reason_symbols = {
                    symbol for symbol, _explanation in reason_catalog
                }

                conditions, query_values = build_date_conditions(
                    start_date, end_exclusive, include_pending_results
                )
                time_conditions, time_values = build_time_conditions(
                    start_time, end_time
                )
                conditions.extend(time_conditions)
                query_values.extend(time_values)
                reason_filter_conditions, reason_filter_values = (
                    build_transaction_filter_conditions(
                        {
                            "ai_decision_reason_msg":
                                filters.get("ai_decision_reason_msg", [])
                        },
                        column_definitions=TRANSACTION_PAGE_COLUMNS,
                        static_options=TRANSACTION_REPORT_STATIC_OPTIONS,
                        expression_for=_transaction_report_expression,
                        legacy_signal_max_id=LEGACY_SIGNAL_MAX_ID,
                        reason_symbols=reason_symbols,
                    )
                )
                conditions.extend(filter_conditions)
                query_values.extend(filter_values)
                conditions.extend(reason_filter_conditions)
                query_values.extend(reason_filter_values)

                where_clause = "WHERE " + " AND ".join(conditions)
                from_clause = build_report_from_clause(variant)
                selected_expressions = ", ".join(
                    definition["expression"]
                    for definition in selected_definitions
                )
                if has_selected_reason_column:
                    selected_expressions += (
                        ", pv.major_version, pv.minor_version"
                    )
                if has_selected_spread_column:
                    selected_expressions += (
                        f", {TRANSACTION_SPREAD_SOURCE_EXPRESSION}"
                    )
                cursor.execute(
                    f"""
                    SELECT {selected_expressions}, COUNT(*) OVER()
                    {from_clause}
                    {where_clause}
                    ORDER BY s.`datetime` DESC, s.id DESC, t.id DESC
                    LIMIT %s OFFSET %s
                    """,
                    (*query_values, page_size + 1, page * page_size),
                )
                database_rows = cursor.fetchall()
                has_next_page = len(database_rows) > page_size
                total_count = (
                    int(database_rows[0][-1]) if database_rows else 0
                )
                page_count = max(
                    1, (total_count + page_size - 1) // page_size
                )
                rows = []
                for row in database_rows[:page_size]:
                    formatted_row = []
                    prompt_version = (
                        (row[len(columns)], row[len(columns) + 1])
                        if has_selected_reason_column
                        else None
                    )
                    for column_index, column_name in enumerate(columns):
                        formatted_row.append(
                            _format_transaction_report_cell(
                                column_name,
                                row[column_index],
                                reason_symbols=reason_symbols,
                                prompt_version=prompt_version,
                            )
                        )
                    if has_selected_spread_column:
                        source_index = len(columns) + (
                            2 if has_selected_reason_column else 0
                        )
                        formatted_row.append(
                            _format_transaction_report_value(
                                row[source_index]
                            )
                        )
                    rows.append(formatted_row)

                aggregate_columns = [
                    (index, definition["summary"], definition["expression"])
                    for index, definition in enumerate(selected_definitions)
                    if definition["summary"] is not None
                ]
                additional_aggregate_columns = [
                    (
                        index,
                        definition["additional_summary"],
                        definition["expression"],
                    )
                    for index, definition in enumerate(selected_definitions)
                    if definition.get("additional_summary") is not None
                ]
                summary_expressions = [
                    f"{summary_type}({expression})"
                    for _index, summary_type, expression in aggregate_columns
                ]
                summary = [
                    ""
                ] * (len(columns) + 3 + 2 * len(additional_aggregate_columns))
                profitability_expression_indexes = {}
                profitability_summary_indexes = {}
                if "deal_20" in columns:
                    profitability_expression_indexes["signal_status"] = len(
                        summary_expressions
                    )
                    profitability_summary_indexes["signal_status"] = len(
                        columns
                    )
                    summary_expressions.extend([
                        "COUNT(DISTINCT CASE "
                        "WHEN p.`100zl_deal_20` > 0 THEN s.id END)",
                        "COUNT(DISTINCT CASE "
                        "WHEN p.`100zl_deal_20` < 0 THEN s.id END)",
                    ])
                if "deal_60" in columns:
                    profitability_expression_indexes["signal_status_60"] = (
                        len(summary_expressions)
                    )
                    profitability_summary_indexes["signal_status_60"] = (
                        len(columns) + 2
                    )
                    summary_expressions.extend([
                        "COUNT(DISTINCT CASE "
                        "WHEN p.`100zl_deal_60` > 0 THEN s.id END)",
                        "COUNT(DISTINCT CASE "
                        "WHEN p.`100zl_deal_60` < 0 THEN s.id END)",
                    ])
                if "transaction_100zl_deal" in columns:
                    profitability_expression_indexes["transaction_status"] = len(
                        summary_expressions
                    )
                    profitability_summary_indexes["transaction_status"] = (
                        len(columns) + 1
                    )
                    summary_expressions.extend([
                        "SUM(CASE "
                        "WHEN t.transaction_100zl_deal > 0 THEN 1 ELSE 0 END)",
                        "SUM(CASE "
                        "WHEN t.transaction_100zl_deal < 0 THEN 1 ELSE 0 END)",
                    ])
                additional_summary_expression_indexes = []
                for additional_index, (
                    column_index,
                    summary_type,
                    expression,
                ) in enumerate(additional_aggregate_columns):
                    additional_summary_expression_indexes.append(
                        (
                            len(summary_expressions),
                            len(columns) + 3 + additional_index,
                            summary_type,
                            column_index,
                        )
                    )
                    summary_expressions.append(
                        f"{summary_type}({expression})"
                    )
                # Procent dodatnich sygnałów ŚREDNIO: osobne sloty po
                # wszystkich sumach, liczone z samego średniego salda.
                average_percentage_expression_indexes = []
                for additional_index, (
                    column_index,
                    _summary_type,
                    _expression,
                ) in enumerate(additional_aggregate_columns):
                    average_percentage_expression_indexes.append(
                        (
                            len(summary_expressions),
                            len(columns)
                            + 3
                            + len(additional_aggregate_columns)
                            + additional_index,
                        )
                    )
                    summary_expressions.extend(
                        _signal_sign_count_expressions(
                            AVERAGE_SIGNAL_BALANCE_EXPRESSIONS[
                                columns[column_index]
                            ]
                        )
                    )
                if summary_expressions:
                    cursor.execute(
                        f"""
                        SELECT {", ".join(summary_expressions)}
                        {from_clause}
                        {where_clause}
                        """,
                        tuple(query_values),
                    )
                    aggregate_values = cursor.fetchone()
                    if aggregate_values is not None:
                        for aggregate_index, (
                            column_index,
                            summary_type,
                            _expression,
                        ) in enumerate(aggregate_columns):
                            value = aggregate_values[aggregate_index]
                            if value is not None or columns[column_index] in {
                                "average_saldo_20_minutes_100zl",
                                "average_saldo_60_minutes_100zl",
                            }:
                                summary_label = (
                                    "Średnia"
                                    if summary_type == "AVG"
                                    else "Suma"
                                )
                                summary[column_index] = (
                                    f"{summary_label}: "
                                    f"{_format_transaction_report_value(value) if value is not None else '-'}"
                                )
                        for (
                            expression_index,
                            summary_index,
                            summary_type,
                            _column_index,
                        ) in additional_summary_expression_indexes:
                            value = aggregate_values[expression_index]
                            summary_label = (
                                "Średnia"
                                if summary_type == "AVG"
                                else "Suma"
                            )
                            summary[summary_index] = (
                                f"{summary_label}: "
                                f"{_format_transaction_report_value(value) if value is not None else '-'}"
                            )
                    if aggregate_values is not None:
                        for column_name, expression_index in (
                            profitability_expression_indexes.items()
                        ):
                            positive_count = int(
                                aggregate_values[expression_index] or 0
                            )
                            negative_count = int(
                                aggregate_values[expression_index + 1] or 0
                            )
                            summary_index = profitability_summary_indexes[
                                column_name
                            ]
                            summary[summary_index] = (
                                _format_positive_signal_percentage(
                                    positive_count, negative_count
                                )
                            )
                        for (
                            expression_index,
                            summary_index,
                        ) in average_percentage_expression_indexes:
                            summary[summary_index] = (
                                _format_positive_signal_percentage(
                                    int(aggregate_values[expression_index] or 0),
                                    int(
                                        aggregate_values[expression_index + 1]
                                        or 0
                                    ),
                                )
                            )
                return rows, summary, has_next_page, page_count
            finally:
                cursor.close()
        finally:
            connection.close()

    def fetch_latest_analysis_candles(
        self, limit: int
    ) -> list[tuple[str, str, str, str, str, str]]:
        """Pobiera do 100 ostatnich świec EUR/USD w kolejności od najnowszej."""
        connection = mysql.connector.connect(**self.database_settings)
        try:
            cursor = connection.cursor()
            try:
                cursor.execute(
                    f"""
                    SELECT
                        datetime,
                        utc_offset_minutes,
                        CAST(open AS CHAR),
                        CAST(high AS CHAR),
                        CAST(low AS CHAR),
                        CAST(close AS CHAR),
                        CAST(volume AS CHAR)
                    FROM {active_candle_source().table}
                    WHERE symbol = 'EUR/USD'
                    ORDER BY DATE_SUB(
                        datetime, INTERVAL utc_offset_minutes MINUTE
                    ) DESC
                    LIMIT %s
                    """,
                    (limit,),
                )
                rows = cursor.fetchall()
                analysis_rows = []
                for (
                    candle_datetime,
                    offset_minutes,
                    open_price,
                    high_price,
                    low_price,
                    close_price,
                    volume,
                ) in rows:
                    utc_datetime = candle_datetime.replace(
                        tzinfo=timezone(timedelta(minutes=offset_minutes))
                    ).astimezone(timezone.utc)
                    analysis_rows.append(
                        (
                            str(int(utc_datetime.timestamp())),
                            open_price,
                            high_price,
                            low_price,
                            close_price,
                            volume if volume is not None else "",
                        )
                    )
                return analysis_rows
            finally:
                cursor.close()
        finally:
            connection.close()

    def fetch_candle_gap_page(
        self, page: int
    ) -> tuple[list[tuple[str, str, str, str, str | None]], bool]:
        """Pobiera stronę luk świecowych, od najnowszego oczekiwanego czasu."""
        page_size = 20
        offset = page * page_size
        connection = mysql.connector.connect(**self.database_settings)
        try:
            cursor = connection.cursor()
            try:
                cursor.execute(
                    """
                    SELECT
                        symbol,
                        candle_datetime_utc,
                        status,
                        detected_at_utc,
                        filled_at_utc
                    FROM candle_gaps
                    ORDER BY candle_datetime_utc DESC, symbol ASC
                    LIMIT %s OFFSET %s
                    """,
                    (page_size + 1, offset),
                )
                rows = cursor.fetchall()
                has_next_page = len(rows) > page_size
                return [
                    (
                        symbol,
                        _format_api_timestamp(candle_datetime_utc),
                        status,
                        _format_api_timestamp(detected_at_utc),
                        (
                            _format_api_timestamp(filled_at_utc)
                            if filled_at_utc is not None
                            else None
                        ),
                    )
                    for (
                        symbol,
                        candle_datetime_utc,
                        status,
                        detected_at_utc,
                        filled_at_utc,
                    ) in rows[:page_size]
                ], has_next_page
            finally:
                cursor.close()
        finally:
            connection.close()

    def grok_sp500_notification_cursor(self) -> int:
        """Zwraca bieżące maksimum ID Groka ES albo 0; błędy MySQL są propagowane."""
        connection = mysql.connector.connect(**self.database_settings)
        try:
            cursor = connection.cursor()
            try:
                cursor.execute(
                    """SELECT COALESCE(MAX(id), 0) FROM signals
                       WHERE product = %s AND BINARY algorithm_name = %s""",
                    ("ES", "Grok-45/S&P500"),
                )
                return int(cursor.fetchone()[0])
            finally:
                cursor.close()
        finally:
            connection.close()

    def grok_sp500_notification_ids(self, after_id: int, limit: int) -> tuple[list[int], bool]:
        """Pobiera do limit ID powiadomień po after_id i flagę kolejnej strony.

        Nie zmienia danych; błędy połączenia i zapytania są propagowane.
        """
        connection = mysql.connector.connect(**self.database_settings)
        try:
            cursor = connection.cursor()
            try:
                cursor.execute(
                    """SELECT id FROM signals
                       WHERE product = %s AND BINARY algorithm_name = %s
                         AND id > %s
                         AND JSON_EXTRACT(signal_parameters, '$.audio_notification')
                             = CAST('true' AS JSON)
                       ORDER BY id ASC LIMIT %s""",
                    ("ES", "Grok-45/S&P500", after_id, limit + 1),
                )
                rows = cursor.fetchall()
                return [int(row[0]) for row in rows[:limit]], len(rows) > limit
            finally:
                cursor.close()
        finally:
            connection.close()

    def fetch_signal_report_options(
        self,
    ) -> dict[str, list[tuple[str, str]]]:
        """Pobiera opcje filtrów sygnałów oraz skonfigurowane weryfikatory."""
        connection = mysql.connector.connect(**self.database_settings)
        try:
            cursor = connection.cursor()
            try:
                cursor.execute(
                    """
                    SELECT DISTINCT product
                    FROM signals
                    WHERE product IS NOT NULL AND product <> ''
                    ORDER BY product
                    """
                )
                products = [str(row[0]) for row in cursor.fetchall()]
                cursor.execute(
                    """
                    SELECT DISTINCT
                        CASE
                            WHEN algorithm_name
                                REGEXP '^[0-9]+([.][0-9]+)?$'
                                AND JSON_UNQUOTE(JSON_EXTRACT(
                                    signal_parameters, '$.instrument'
                                )) = product
                                AND JSON_CONTAINS_PATH(
                                    signal_parameters, 'one', '$.parameters'
                                ) = 1
                                THEN %s
                            ELSE algorithm_name
                        END AS display_algorithm
                    FROM signals
                    WHERE algorithm_name IS NOT NULL
                    ORDER BY display_algorithm
                    """,
                    (GROK45_V2_STRATEGY_NAME,),
                )
                algorithms = [
                    str(row[0]) for row in cursor.fetchall()
                    if row[0] is not None
                ]
                verifier_options = [
                    (
                        f"verifier_{decision}:{provider_id}",
                        f"{label}: {answer}",
                    )
                    for provider_id, label in self.configured_verifier_providers()
                    for decision, answer in (
                        ("accept", "TAK"),
                        ("decline", "NIE"),
                    )
                ]
                return {
                    "product": [(value, value) for value in products],
                    "algorithm": [(value, value) for value in algorithms],
                    "ai_decision": verifier_options,
                }
            finally:
                cursor.close()
        finally:
            connection.close()

    def fetch_signal_page(
        self,
        page: int,
        start_date: date | None = None,
        end_date: date | None = None,
        filters: dict[str, list[str]] | None = None,
    ) -> tuple[list[tuple[str, ...]], bool, int, str, str]:
        """Pobiera stronę sygnałów z filtrami, decyzjami AI i wynikiem 20 min."""
        page_size = 12
        offset = page * page_size
        if (start_date is None) != (end_date is None):
            raise ValueError("Należy podać obie daty zakresu sygnałów.")
        if start_date is not None and end_date < start_date:
            raise ValueError("Data końcowa nie może być wcześniejsza.")

        report_filters = filters or {}
        conditions = []
        query_values: list[Any] = []
        latest_ai_decisions = _LATEST_AI_DECISIONS_SQL
        selected_signal_ids = report_filters.get("signal_id", [])
        if selected_signal_ids:
            if any(
                not isinstance(signal_id, str)
                or not signal_id
                or len(signal_id) > 20
                or not signal_id.isascii()
                or not signal_id.isdigit()
                or int(signal_id) < 1
                for signal_id in selected_signal_ids
            ):
                raise ValueError("Filtr ID sygnału zawiera nieprawidłową wartość.")
            placeholders = ", ".join(
                "%s" for _ in selected_signal_ids
            )
            conditions.append(f"s.id IN ({placeholders})")
            query_values.extend(selected_signal_ids)
        if start_date is not None and end_date is not None:
            conditions.extend(["s.`datetime` >= %s", "s.`datetime` < %s"])
            query_values.extend(
                (start_date, end_date + timedelta(days=1))
            )
        for filter_name in ("product", "algorithm"):
            selected_values = report_filters.get(filter_name, [])
            if selected_values:
                if filter_name == "product":
                    expression = "s.product"
                else:
                    expression = """
                        CASE
                            WHEN s.algorithm_name
                                REGEXP '^[0-9]+([.][0-9]+)?$'
                                AND JSON_UNQUOTE(JSON_EXTRACT(
                                    s.signal_parameters, '$.instrument'
                                )) = s.product
                                AND JSON_CONTAINS_PATH(
                                    s.signal_parameters, 'one', '$.parameters'
                                ) = 1
                                THEN %s
                            ELSE s.algorithm_name
                        END
                    """
                    query_values.append(GROK45_V2_STRATEGY_NAME)
                placeholders = ", ".join(["%s"] * len(selected_values))
                conditions.append(f"{expression} IN ({placeholders})")
                query_values.extend(selected_values)

        selected_decisions = report_filters.get("ai_decision", [])
        if selected_decisions:
            configured_verifiers: list[tuple[str, str]] = []
            if any(
                isinstance(value, str) and value.startswith("verifier_")
                for value in selected_decisions
            ):
                configured_verifiers = self.configured_verifier_providers()
            decision_condition, decision_values = (
                _build_signal_ai_decision_filter(
                    selected_decisions,
                    configured_verifiers,
                )
            )
            if decision_condition is not None:
                conditions.append(decision_condition)
                query_values.extend(decision_values)

        selected_profit_signs = report_filters.get("deal_20_sign", [])
        if selected_profit_signs:
            if not set(selected_profit_signs).issubset(
                {"positive", "negative"}
            ):
                raise ValueError("Filtr wyniku sygnału zawiera nieznaną opcję.")
            sign_conditions = []
            if "positive" in selected_profit_signs:
                sign_conditions.append("p.`100zl_deal_20` >= 0")
            if "negative" in selected_profit_signs:
                sign_conditions.append("p.`100zl_deal_20` < 0")
            conditions.append(
                "(" + " OR ".join(sign_conditions) + ")"
            )

        selected_directions = report_filters.get("signal_direction", [])
        if selected_directions:
            if not set(selected_directions).issubset({"long", "short"}):
                raise ValueError("Filtr statusu sygnału zawiera nieznaną opcję.")
            placeholders = ", ".join(["%s"] * len(selected_directions))
            conditions.append(
                f"LOWER(s.`signal`) IN ({placeholders})"
            )
            query_values.extend(selected_directions)

        selected_average_signs = report_filters.get(
            "average_saldo_20_sign", []
        )
        if selected_average_signs:
            if not set(selected_average_signs).issubset(
                {"positive", "negative"}
            ):
                raise ValueError(
                    "Filtr średniego salda zawiera nieznaną opcję."
                )
            average_sign_conditions = []
            if "positive" in selected_average_signs:
                average_sign_conditions.append(
                    "p.average_saldo_20_minutes > 0"
                )
            if "negative" in selected_average_signs:
                average_sign_conditions.append(
                    "p.average_saldo_20_minutes < 0"
                )
            conditions.append(
                "(" + " OR ".join(average_sign_conditions) + ")"
            )

        selected_max_profit_signs = report_filters.get(
            "max_profit_20_sign", []
        )
        if selected_max_profit_signs:
            if not set(selected_max_profit_signs).issubset(
                {"positive", "negative"}
            ):
                raise ValueError(
                    "Filtr maksymalnego zysku zawiera nieznaną opcję."
                )
            max_profit_sign_conditions = []
            if "positive" in selected_max_profit_signs:
                max_profit_sign_conditions.append(
                    "p.`100zl_deal_20` > 0"
                )
            if "negative" in selected_max_profit_signs:
                max_profit_sign_conditions.append(
                    "p.`100zl_deal_20` < 0"
                )
            conditions.append(
                "(" + " OR ".join(max_profit_sign_conditions) + ")"
            )

        where_clause = (
            "WHERE " + " AND ".join(conditions) if conditions else ""
        )
        ai_verifier_summary = f"""
            LEFT JOIN (
                SELECT verifier_results.signal_id,
                       JSON_OBJECTAGG(
                           verifier_results.verifier_name,
                           verifier_results.verdict
                       ) AS decisions
                FROM (
                    SELECT verifier_totals.signal_id,
                           verifier_totals.verifier_name,
                           CASE
                               WHEN SUM(verifier_totals.accept_count) > 0
                                   THEN 'TAK'
                               WHEN SUM(verifier_totals.decision_count) > 0
                                   THEN 'NIE'
                               ELSE 'OCZEKUJE'
                           END AS verdict
                    FROM (
                        SELECT t.signal_id,
                               CASE
                                   WHEN LOWER(COALESCE(
                                       ad.provider_id, t.verifier_id
                                   )) = 'claude_sonnet55'
                                       OR LOWER(COALESCE(
                                           ad.ai_name, t.verifier_id
                                       )) LIKE '%claude%' THEN 'Claude'
                                   WHEN LOWER(COALESCE(
                                       ad.provider_id, t.verifier_id
                                   )) = 'groq'
                                       OR LOWER(COALESCE(
                                           ad.ai_name, t.verifier_id
                                       )) LIKE '%qwen%'
                                       OR LOWER(COALESCE(
                                           ad.ai_name, t.verifier_id
                                       )) LIKE '%groq%' THEN 'Qwen'
                                   WHEN LOWER(COALESCE(
                                       ad.provider_id, t.verifier_id
                                   )) = 'gemini'
                                       OR LOWER(COALESCE(
                                           ad.ai_name, t.verifier_id
                                       )) LIKE '%gemini%' THEN 'Gemini'
                                   WHEN LOWER(COALESCE(
                                       ad.provider_id, t.verifier_id
                                   )) = 'openrouter'
                                       OR LOWER(COALESCE(
                                           ad.ai_name, t.verifier_id
                                       )) LIKE '%openrouter%' THEN 'ORouter'
                                   WHEN LOWER(COALESCE(
                                       ad.provider_id, t.verifier_id
                                   )) = 'cloudflare'
                                       OR LOWER(COALESCE(
                                           ad.ai_name, t.verifier_id
                                       )) LIKE '%cloudflare%' THEN 'CFlare'
                                   WHEN LOWER(COALESCE(
                                       ad.provider_id, t.verifier_id
                                   )) = 'grok'
                                       OR LOWER(COALESCE(
                                           ad.ai_name, t.verifier_id
                                       )) LIKE '%grok%' THEN 'Grok'
                                   ELSE SUBSTRING_INDEX(
                                       COALESCE(ad.ai_name, t.verifier_id),
                                       ' ', 1
                                   )
                               END AS verifier_name,
                               SUM(CASE
                                   WHEN ad.ai_decision = 'accept' THEN 1
                                   ELSE 0
                               END) AS accept_count,
                               COUNT(ad.id) AS decision_count
                        FROM transactions AS t
                        LEFT JOIN ({latest_ai_decisions}) AS ad
                            ON ad.transaction_id = t.id
                        GROUP BY t.signal_id, t.verifier_id, verifier_name
                    ) AS verifier_totals
                    GROUP BY verifier_totals.signal_id,
                             verifier_totals.verifier_name
                ) AS verifier_results
                GROUP BY verifier_results.signal_id
            ) AS ai_verifier_summary
                ON ai_verifier_summary.signal_id = s.id
        """
        connection = mysql.connector.connect(**self.database_settings)
        try:
            cursor = connection.cursor()
            try:
                cursor.execute(
                    f"""
                    SELECT
                        s.id,
                        s.`datetime`,
                        s.product,
                        s.`signal`,
                        CASE
                            WHEN s.algorithm_name
                                REGEXP '^[0-9]+([.][0-9]+)?$'
                                AND JSON_UNQUOTE(JSON_EXTRACT(
                                    s.signal_parameters, '$.instrument'
                                )) = s.product
                                AND JSON_CONTAINS_PATH(
                                    s.signal_parameters, 'one', '$.parameters'
                                ) = 1
                                THEN %s
                            ELSE s.algorithm_name
                        END,
                        CAST(COALESCE(
                            ai_verifier_summary.decisions, JSON_OBJECT()
                        ) AS CHAR),
                        COALESCE(CAST(s.transaction_id AS CHAR), '--'),
                        s.candles_count,
                        CAST(s.signal_parameters AS CHAR),
                        COALESCE(
                            CAST(p.average_saldo_20_minutes AS CHAR), ''
                        ),
                        COALESCE(CAST(p.`100zl_deal_20` AS CHAR), ''),
                        COALESCE(
                            CAST(AVG(p.average_saldo_20_minutes) OVER() AS CHAR),
                            ''
                        ),
                        COALESCE(
                            CAST(SUM(p.`100zl_deal_20`) OVER() AS CHAR), ''
                        ),
                        COUNT(*) OVER()
                    FROM signals AS s
                    LEFT JOIN signal_potention AS p ON p.signal_id = s.id
                    LEFT JOIN ai_verification_jobs AS verification_job
                        ON verification_job.signal_id = s.id
                    {ai_verifier_summary}
                    {where_clause}
                    ORDER BY s.`datetime` DESC, s.id DESC
                    LIMIT %s OFFSET %s
                    """,
                    (
                        GROK45_V2_STRATEGY_NAME,
                        *query_values,
                        page_size + 1,
                        offset,
                    ),
                )
                rows = cursor.fetchall()
                has_next_page = len(rows) > page_size
                total_count = int(rows[0][13]) if rows else 0
                page_count = max(
                    1, (total_count + page_size - 1) // page_size
                )
                formatted_rows = [
                    (
                        str(signal_id),
                        _format_api_timestamp(signal_datetime),
                        product,
                        signal_direction,
                        algorithm_name,
                        ai_decision,
                        transaction_id,
                        str(candles_count),
                        signal_parameters,
                        average_saldo_20_minutes,
                        max_profit_after_20_minutes,
                    )
                    for (
                        signal_id,
                        signal_datetime,
                        product,
                        signal_direction,
                        algorithm_name,
                        ai_decision,
                        transaction_id,
                        candles_count,
                        signal_parameters,
                        average_saldo_20_minutes,
                        max_profit_after_20_minutes,
                        average_saldo_summary,
                        max_profit_summary,
                        _total_count,
                    ) in rows[:page_size]
                ]
                summary = (
                    str(rows[0][11] or ""),
                    str(rows[0][12] or ""),
                ) if rows else ("", "")
                return (
                    formatted_rows,
                    has_next_page,
                    page_count,
                    *summary,
                )
            finally:
                cursor.close()
        finally:
            connection.close()

    # Backend
    def fetch_signal_potential(
        self, signal_id: int
    ) -> tuple[str, ...] | None:
        """Pobiera salda świec oraz wyniki agregowane wskazanego sygnału."""
        connection = mysql.connector.connect(**self.database_settings)
        try:
            cursor = connection.cursor()
            try:
                candle_balance_columns = ",\n".join(
                    f"CAST(p.`{column_name}` AS CHAR)"
                    for column_name in SINGLE_CANDLE_BALANCE_COLUMNS
                )
                cursor.execute(
                    f"""
                    SELECT
                        CAST(p.saldo_20_aggr_candles AS CHAR),
                        CAST(p.best_candle_20_minute AS CHAR),
                        CAST(p.`100zl_deal_20` AS CHAR),
                        CAST(p.average_spread AS CHAR),
                        CAST(p.best_candle_60_minute AS CHAR),
                        CAST(p.saldo_60_aggr_candles AS CHAR),
                        CAST(p.`100zl_deal_60` AS CHAR),
                        CAST(p.average_saldo_20_minutes AS CHAR),
                        CAST(p.average_saldo_60_minutes AS CHAR),
                        COALESCE(CAST(p.potential_calculated AS CHAR), '0'),
                        {candle_balance_columns},
                        CASE WHEN p.signal_id IS NULL THEN '0' ELSE '1' END
                    FROM signals AS s
                    LEFT JOIN signal_potention AS p ON p.signal_id = s.id
                    WHERE s.id = %s
                    """,
                    (signal_id,),
                )
                row = cursor.fetchone()
                if row is None:
                    return None
                return tuple(
                    "" if value is None else str(value) for value in row
                )
            finally:
                cursor.close()
        finally:
            connection.close()

    def fetch_signal_ai_verifications(
        self, signal_id: int
    ) -> list[tuple[str, str, str, str]]:
        """Pobiera najnowszą decyzję i powód każdego weryfikatora oraz trybu."""
        connection = mysql.connector.connect(**self.database_settings)
        try:
            cursor = connection.cursor()
            try:
                cursor.execute(
                    """
                    SELECT
                        decision.ai_name,
                        decision.`mode`,
                        decision.ai_decision,
                        decision.ai_decision_reason_msg
                    FROM `transactions` AS transaction_record
                    JOIN ai_decisions AS decision
                        ON decision.transaction_id = transaction_record.id
                    JOIN (
                        SELECT transaction_id, MAX(`version`) AS latest_version
                        FROM ai_decisions
                        GROUP BY transaction_id
                    ) AS latest
                        ON latest.transaction_id = decision.transaction_id
                        AND latest.latest_version = decision.`version`
                    WHERE transaction_record.signal_id = %s
                    ORDER BY
                        decision.ai_name,
                        transaction_record.verifier_id,
                        CASE decision.`mode`
                            WHEN 'aggressive' THEN 0
                            ELSE 1
                        END
                    """,
                    (signal_id,),
                )
                rows = cursor.fetchall()
                return [
                    (
                        "" if row[0] is None else str(row[0]),
                        "" if row[1] is None else str(row[1]),
                        "" if row[2] is None else str(row[2]),
                        "" if row[3] is None else str(row[3]),
                    )
                    for row in rows
                ]
            finally:
                cursor.close()
        finally:
            connection.close()

    # :)


repository = MarketDataRepository()
eurusd_strategy = EURUSDStrategyV1()
dax40_strategy = DAX40StrategyV1()
dax40_storage = DAX40Storage()
chat_dax40_strategy = ChatDAX40Strategy(market_is_open=is_market_open)
chat_dax40_storage = DAX40SignalStorage(repository)
usdmxn_strategy = USDMXNStrategyV1(market_is_open=is_market_open)
usdmxn_storage = USDMXNSignalStorage(repository)
usdjpy_strategy = USDJPYStrategyV1(market_is_open=is_market_open)
usdjpy_storage = USDJPYSignalStorage(repository)
grok45_usdmxn_strategy = Grok45USDMXNStrategy(market_is_open=is_market_open)
grok45_usdmxn_storage = Grok45USDMXNSignalStorage(repository)
btcusd_strategy = BTCUSDStrategyV1()
btcusd_storage = BTCUSDSignalStorage(repository)
chat_gpt6_btcusd_strategy = ChatGPT6BTCUSDStrategy()
chat_gpt6_btcusd_storage = ChatGPT6BTCUSDSignalStorage(repository)
claude_btcusd_strategy = ClaudeBTCUSDStrategy()
claude_btcusd_storage = ClaudeBTCUSDStorage(repository)
human_random_strategy = human_package.RandomStrategyV1()
human_simple_strategy = human_package.SimpleStrategyV2()
HUMAN_RANDOM_STRATEGY_NAME = human_package.RANDOM_STRATEGY_NAME
HUMAN_SIMPLE_V1_STRATEGY_NAME = human_package.SIMPLE_V1_STRATEGY_NAME
HUMAN_SIMPLE_STRATEGY_NAME = human_package.SIMPLE_V2_STRATEGY_NAME
HUMAN_REFERENCE_STRATEGY_NAMES = (
    HUMAN_RANDOM_STRATEGY_NAME,
    HUMAN_SIMPLE_V1_STRATEGY_NAME,
    HUMAN_SIMPLE_STRATEGY_NAME,
)
HUMAN_ACTIVE_REFERENCE_STRATEGY_NAMES = (
    HUMAN_RANDOM_STRATEGY_NAME,
    HUMAN_SIMPLE_STRATEGY_NAME,
)
HUMAN_REFERENCE_EXCLUDED_SYMBOLS = frozenset({"GER30", "ES"})
HUMAN_RANDOM_HISTORY_COUNT = 6
HUMAN_SIMPLE_HISTORY_COUNT = human_package.SIMPLE_V2_CANDLE_COUNT
IBKR_FRESHNESS_CHECK_INTERVAL_SECONDS = 60
IBKR_FRESHNESS_SCAN_WINDOW = timedelta(days=14)
strategy_lock = Lock()


class IBKRCandleFreshnessMonitor:
    """Wykrywa brak zapisanych świec w aktywnych minutach sesji IBKR."""

    def __init__(self, repository: MarketDataRepository) -> None:
        """Przygotowuje monitor odczytujący ostatni zapis każdego symbolu.

        Args:
            repository: Repozytorium odczytujące ostatnie czasy świec IBKR.
        """
        self._repository = repository
        self._started_at = datetime.now(timezone.utc)
        self._stale_symbols: set[str] = set()
        self._stop_event = Event()
        self._thread = Thread(
            target=self._run,
            name="ibkr-candle-freshness",
            daemon=True,
        )

    def start(self) -> None:
        """Uruchamia cykliczne sprawdzanie świeżości świec.

        Raises:
            RuntimeError: Gdy wątek monitora został już uruchomiony.
        """
        self._thread.start()

    def stop(self) -> None:
        """Zatrzymuje monitor i czeka na zakończenie bieżącego odczytu.

        Returns:
            None.
        """
        self._stop_event.set()
        self._thread.join(timeout=IBKR_FRESHNESS_CHECK_INTERVAL_SECONDS + 5)
        if self._thread.is_alive():
            logger.error(
                "Monitor świeżości świec IBKR nie zakończył pracy "
                "w wyznaczonym czasie."
            )

    def check_once(self, now: datetime | None = None) -> None:
        """Sprawdza opóźnienie świec względem sesji i zapisuje zmianę stanu.

        Args:
            now: Czas UTC do testów; domyślnie bieżący czas.

        Raises:
            mysql.connector.Error: Gdy odczyt ostatnich świec z bazy zawiedzie.
            ValueError: Gdy czas przekazany do sprawdzenia nie ma strefy.
        """
        check_time = now or datetime.now(timezone.utc)
        if check_time.tzinfo is None or check_time.utcoffset() is None:
            raise ValueError("Czas watchdogu musi zawierać strefę czasową.")
        check_time = check_time.astimezone(timezone.utc)
        latest_by_symbol = self._repository.fetch_latest_ibkr_candle_times()

        for symbol in get_monitored_symbols():
            last_saved = latest_by_symbol.get(symbol)
            reference_time = last_saved or self._started_at
            stale_threshold = get_stale_candle_threshold_minutes(symbol)
            missing_minutes = self._missing_expected_minutes(
                symbol,
                reference_time,
                check_time,
                stale_threshold,
            )
            if len(missing_minutes) >= stale_threshold:
                if symbol not in self._stale_symbols:
                    self._stale_symbols.add(symbol)
                    logger.error(
                        "Watchdog IBKR: brak %s kolejnych świec M1 dla %s "
                        "w aktywnej sesji; ostatnia oczekiwana minuta=%s, "
                        "ostatni zapis=%s.",
                        len(missing_minutes),
                        symbol,
                        missing_minutes[0].isoformat(),
                        (
                            last_saved.isoformat()
                            if last_saved is not None
                            else "brak wcześniejszego zapisu"
                        ),
                    )
            elif symbol in self._stale_symbols:
                self._stale_symbols.remove(symbol)
                logger.warning(
                    "Watchdog IBKR: świeżość danych dla %s została "
                    "przywrócona; ostatni zapis=%s.",
                    symbol,
                    (
                        last_saved.isoformat()
                        if last_saved is not None
                        else "brak wcześniejszego zapisu"
                    ),
                )

    @staticmethod
    def _missing_expected_minutes(
        symbol: str,
        last_saved: datetime,
        now: datetime,
        maximum_count: int,
    ) -> list[datetime]:
        """Zwraca brakujące minuty sesji, pomijając przerwy i święta.

        Args:
            symbol: Symbol produktu określający sesję i kalendarz.
            last_saved: Czas ostatniej świecy zapisanej w bazie.
            now: Bieżący czas UTC używany do wyznaczenia świec zakończonych.
            maximum_count: Maksymalna liczba brakujących minut do policzenia.

        Returns:
            Brakujące czasy UTC, od najnowszego do najstarszego.
        """
        last_complete_minute = (
            now.replace(second=0, microsecond=0) - timedelta(minutes=2)
        )
        scan_start = max(
            last_saved,
            now - IBKR_FRESHNESS_SCAN_WINDOW,
        )
        missing_minutes = []
        expected_minute = last_complete_minute
        while (
            expected_minute > scan_start
            and len(missing_minutes) < maximum_count
        ):
            if is_market_open(symbol, expected_minute):
                missing_minutes.append(expected_minute)
            expected_minute -= timedelta(minutes=1)
        return missing_minutes

    def _run(self) -> None:
        """Uruchamia watchdog i loguje błędy bez wyłączania wątku.

        Returns:
            None.
        """
        while not self._stop_event.is_set():
            try:
                self.check_once()
            except Exception:
                logger.exception(
                    "Nie udało się sprawdzić świeżości danych IBKR."
                )
            self._stop_event.wait(IBKR_FRESHNESS_CHECK_INTERVAL_SECONDS)


def start_ctrader_candle_worker(
    database_settings: dict[str, Any],
    on_new_candles: Callable[[list[CTraderCandleRecord]], None] | None = None,
    on_history_saved: Callable[[list[str]], None] | None = None,
) -> CTraderCandleWorker | None:
    """Uruchamia zbieranie świec cTrader, niezależnie od IBKR.

    Args:
        database_settings: Ustawienia MySQL.
        on_new_candles: Odbiorca nowych świec (uruchamia strategie).
        on_history_saved: Odbiorca instrumentów z dosłanymi świecami
            (rozlicza transakcje bez uruchamiania strategii).

    Returns:
        Działający wątek albo ``None``, gdy cTrader nie jest skonfigurowany
        lub ma błędne ustawienia (reszta aplikacji działa dalej).
    """
    try:
        if not get_ctrader_config().is_configured:
            return None
        worker = get_ctrader_candle_worker(
            database_settings, on_new_candles, on_history_saved
        )
    except (CTraderConfigurationError, CTraderTokenStoreError) as error:
        logger.error("cTrader: świece nie będą pobierane: %s", error)
        return None
    worker.start()
    return worker


@asynccontextmanager
async def lifespan(application: FastAPI):
    """Przygotowuje tabele przed obsługą żądań i pobiera brakujące świece."""
    configured_log_directory = os.environ.get("GIEDA_LOG_DIRECTORY")
    if configured_log_directory:
        log_directory = Path(configured_log_directory)
    else:
        source_file = Path(__file__).resolve()
        project_root = next(
            (
                parent
                for parent in source_file.parents
                if (parent / ".git").exists()
            ),
            source_file.parent,
        )
        log_directory = project_root / "logs"
    configure_error_file_logging(log_directory)

    repository.initialize()
    application.state.todo_repository = TodoRepository(
        repository.database_settings
    )
    # Backend: moduł rzeczywistego handlu współdzieli filtry z widokiem Transakcje.
    def build_real_trade_conditions(
        filters: dict[str, list[str]],
    ) -> tuple[list[str], list[Any]]:
        """Zamienia filtry na warunki SQL tymi samymi regułami co raport."""
        return build_transaction_filter_conditions(
            filters,
            column_definitions=TRANSACTION_REPORT_COLUMNS,
            static_options=TRANSACTION_REPORT_STATIC_OPTIONS,
            expression_for=_transaction_report_expression,
            legacy_signal_max_id=LEGACY_SIGNAL_MAX_ID,
        )

    real_trade_filters = RealTradeFilterRepository(
        repository.database_settings,
        lambda filters: build_real_trade_conditions(filters),
    )
    application.state.real_trade_filters = real_trade_filters
    application.state.real_trade_proposals = RealTradeProposalRepository(
        repository.database_settings
    )
    application.state.real_trade_orders = RealTradeOrderRepository(
        repository.database_settings
    )
    application.state.real_trade_comparison = ComparisonRepository(
        repository.database_settings
    )
    real_trade_worker = RealTradeProposalWorker(
        RealTradeProposalMatcher(
            repository.database_settings,
            real_trade_filters,
            build_report_from_clause(ORIGINAL_VARIANT),
            build_real_trade_conditions,
        )
    )
    
    # Backend - Pobieranie brakujących świec dla wszystkich monitorowanych symboli z retry
    monitored_symbols = get_monitored_symbols()
    print(f"[Startup] Pobieranie brakujących świec dla {len(monitored_symbols)} symboli...")
    for symbol in monitored_symbols:
        if is_ibkr_product(symbol):
            print(
                f"[Startup] {symbol}: luki obsługuje strumień IBKR; "
                "pomijam starszą tabelę candles."
            )
            continue
        try:
            has_missing, missing_times, total_count = repository.retry_fetch_missing_candles(
                symbol, limit=50, max_retries=3, retry_delay_seconds=2
            )
            if has_missing and missing_times:
                print(
                    f"[Startup] {symbol}: znaleziono {total_count} brakujących świec, "
                    f"ładuję {len(missing_times)} najnowszych..."
                )
            else:
                print(f"[Startup] {symbol}: brak brakujących świec")
        except Exception:
            logger.exception(
                "[Startup] Błąd przy pobieraniu brakujących świec dla %s.",
                symbol,
            )
    
    with strategy_lock:
        candle_history = repository.fetch_candle_history("EUR/USD")
        eurusd_strategy.warm_up(candle_history)
        app.state.grok45_v2_candles = _grok45_candles_from_history(
            candle_history
        )
        app.state.strategy_ready = True
    print("[Startup] Aplikacja gotowa do obsługi żądań.")
    worker: GrokSP500Worker | None = None
    if is_monitored_product("ES"):
        worker = GrokSP500Worker()
    else:
        print("[Startup] Pętla Grok S&P 500 pominięta: ES nie jest monitorowany.")
    application.state.grok_sp500_worker = worker
    ai_verification_worker = AIVerificationWorker(repository)
    application.state.ai_verification_worker = ai_verification_worker
    ibkr_freshness_monitor = IBKRCandleFreshnessMonitor(repository)
    application.state.ibkr_freshness_monitor = ibkr_freshness_monitor
    # Strategie na świecach cTrader działają tylko, gdy to aktywne źródło.
    ctrader_trigger = None
    if active_candle_source() is CandleSource.CTRADER:
        ctrader_trigger = CTraderStrategyTrigger(
            _process_ctrader_candle, application.state.ctrader_sounds
        )
    # Backend: świece zapisane przed restartem mogły nie rozliczyć transakcji.
    transaction_catch_up = OpenTransactionCatchUp(repository.database_settings)
    transaction_catch_up.run_all()
    ctrader_candle_worker = start_ctrader_candle_worker(
        repository.database_settings,
        ctrader_trigger.submit if ctrader_trigger else None,
        transaction_catch_up.run_ctrader,
    )
    application.state.ctrader_candle_worker = ctrader_candle_worker
    worker_started = False
    ai_verification_worker_started = False
    ibkr_freshness_monitor_started = False
    real_trade_worker_started = False
    try:
        if worker is not None:
            worker.start()
            worker_started = True
        ai_verification_worker.start()
        ai_verification_worker_started = True
        ibkr_freshness_monitor.start()
        ibkr_freshness_monitor_started = True
        real_trade_worker.start()
        real_trade_worker_started = True
        yield
    finally:
        if ctrader_candle_worker is not None:
            ctrader_candle_worker.stop()
        if ctrader_trigger is not None:
            ctrader_trigger.stop()
        if real_trade_worker_started:
            real_trade_worker.stop()
        if ibkr_freshness_monitor_started:
            ibkr_freshness_monitor.stop()
        if worker_started and worker is not None:
            worker.stop()
        if ai_verification_worker_started:
            ai_verification_worker.stop()


app = FastAPI(title="gie-da market data API", lifespan=lifespan)
app.include_router(real_trading_router)
app.include_router(ctrader_router)
app.state.ctrader_sounds = SignalSoundCounter()
install_callback_log_redaction()


class TodoTitleRequest(BaseModel):
    """Waliduje nazwę zadania głównego lub podrzędnego."""

    title: str

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str) -> str:
        """Odrzuca nazwę pustą lub złożoną wyłącznie z białych znaków."""
        normalized = value.strip()
        if not normalized:
            raise ValueError("Nazwa zadania nie może być pusta.")
        return normalized


class TodoCompletionRequest(BaseModel):
    """Przechowuje nowy stan ukończenia podzadania."""

    completed: bool


class TodoMoveRequest(BaseModel):
    """Wskazuje kierunek przesunięcia zadania na liście."""

    direction: Literal["up", "down"]


class TodoTextRequest(BaseModel):
    """Przechowuje prompt albo opis bez limitu długości aplikacji."""

    value: str


class TodoWeeklyReviewRequest(BaseModel):
    """Przekazuje nazwy widoków zarejestrowanych przez aplikację C++."""

    view_names: list[str] = Field(min_length=1)


def _seconds_until_next_todo_review(now: datetime) -> int:
    """Wylicza czas do następnego poniedziałku o 10:00 w Warszawie."""
    if now.weekday() == 0 and now.hour < 10:
        next_review = now.replace(
            hour=10, minute=0, second=0, microsecond=0
        )
    else:
        days_until_monday = (7 - now.weekday()) % 7
        if days_until_monday == 0:
            days_until_monday = 7
        next_monday = now.date() + timedelta(days=days_until_monday)
        next_review = now.replace(
            year=next_monday.year,
            month=next_monday.month,
            day=next_monday.day,
            hour=10,
            minute=0,
            second=0,
            microsecond=0,
        )
    elapsed_seconds = (
        next_review.astimezone(timezone.utc)
        - now.astimezone(timezone.utc)
    ).total_seconds()
    return max(1, math.ceil(elapsed_seconds))


@app.get("/health")
def health() -> dict[str, str]:
    """Zwraca prostą odpowiedź kontrolną dla lokalnego API."""
    return {"status": "ok"}


@app.get("/api/todos", response_class=Response)
def list_todo_tasks(request: Request) -> Response:
    """Udostępnia zadania w bezpiecznym dla dowolnego tekstu formacie TSV."""
    try:
        tasks = request.app.state.todo_repository.list_tasks()
    except mysql.connector.Error as error:
        raise HTTPException(
            status_code=503,
            detail="Nie udało się pobrać zadań To-do z bazy danych.",
        ) from error

    lines: list[str] = []
    for task in tasks:
        lines.append(
            "\t".join(
                (
                    "M",
                    str(task["id"]),
                    quote(task["title"], safe="-_.~"),
                    task["created_at"],
                    task["updated_at"],
                )
            )
        )
        for subtask in task["subtasks"]:
            lines.append(
                "\t".join(
                    (
                        "S",
                        str(subtask["id"]),
                        str(task["id"]),
                        quote(subtask["title"], safe="-_.~"),
                        "1" if subtask["completed"] else "0",
                        "1" if subtask["hidden"] else "0",
                        "1" if subtask["prompt_exists"] else "0",
                        "1" if subtask["description_exists"] else "0",
                        subtask["created_at"],
                        subtask["updated_at"],
                    )
                )
            )
    return Response(
        content="\n".join(lines),
        media_type="text/plain; charset=utf-8",
    )


@app.post("/api/todos/main", status_code=201)
def create_todo_main_task(
    payload: TodoTitleRequest, request: Request
) -> dict[str, int]:
    """Zapisuje nowe zadanie główne."""
    try:
        task_id = request.app.state.todo_repository.create_main_task(
            payload.title
        )
    except mysql.connector.Error as error:
        raise HTTPException(
            status_code=503,
            detail="Nie udało się zapisać zadania głównego.",
        ) from error
    return {"id": task_id}


@app.put("/api/todos/main/{main_task_id}/title")
def update_todo_main_task_title(
    main_task_id: int, payload: TodoTitleRequest, request: Request
) -> dict[str, bool]:
    """Zmienia nazwę istniejącego zadania głównego."""
    if main_task_id < 1:
        raise HTTPException(status_code=422, detail="Nieprawidłowe ID zadania.")
    try:
        updated = request.app.state.todo_repository.update_main_task_title(
            main_task_id, payload.title
        )
    except mysql.connector.Error as error:
        raise HTTPException(
            status_code=503,
            detail="Nie udało się zmienić nazwy zadania głównego.",
        ) from error
    if not updated:
        raise HTTPException(
            status_code=404, detail="Nie znaleziono zadania głównego."
        )
    return {"updated": True}


@app.post("/api/todos/main/{main_task_id}/subtasks", status_code=201)
def create_todo_subtask(
    main_task_id: int, payload: TodoTitleRequest, request: Request
) -> dict[str, int]:
    """Dodaje podzadanie wskazanemu zadaniu głównemu."""
    if main_task_id < 1:
        raise HTTPException(status_code=422, detail="Nieprawidłowe ID zadania.")
    try:
        subtask_id = request.app.state.todo_repository.create_subtask(
            main_task_id, payload.title
        )
    except mysql.connector.Error as error:
        raise HTTPException(
            status_code=503,
            detail="Nie udało się zapisać zadania podrzędnego.",
        ) from error
    if subtask_id is None:
        raise HTTPException(
            status_code=404, detail="Nie znaleziono zadania głównego."
        )
    return {"id": subtask_id}


@app.put("/api/todos/subtasks/{subtask_id}/title")
def update_todo_subtask_title(
    subtask_id: int, payload: TodoTitleRequest, request: Request
) -> dict[str, bool]:
    """Zmienia nazwę istniejącego podzadania."""
    if subtask_id < 1:
        raise HTTPException(status_code=422, detail="Nieprawidłowe ID zadania.")
    try:
        updated = request.app.state.todo_repository.update_subtask_title(
            subtask_id, payload.title
        )
    except mysql.connector.Error as error:
        raise HTTPException(
            status_code=503,
            detail="Nie udało się zmienić nazwy zadania podrzędnego.",
        ) from error
    if not updated:
        raise HTTPException(
            status_code=404, detail="Nie znaleziono zadania podrzędnego."
        )
    return {"updated": True}


@app.patch("/api/todos/subtasks/{subtask_id}/completion")
def set_todo_subtask_completion(
    subtask_id: int, payload: TodoCompletionRequest, request: Request
) -> dict[str, bool]:
    """Zapisuje stan podzadania; stan rodzica pozostaje wyliczany."""
    if subtask_id < 1:
        raise HTTPException(status_code=422, detail="Nieprawidłowe ID zadania.")
    try:
        updated = request.app.state.todo_repository.set_subtask_completed(
            subtask_id, payload.completed
        )
    except mysql.connector.Error as error:
        raise HTTPException(
            status_code=503,
            detail="Nie udało się zmienić stanu zadania podrzędnego.",
        ) from error
    if not updated:
        raise HTTPException(
            status_code=404, detail="Nie znaleziono zadania podrzędnego."
        )
    return {"completed": payload.completed}


@app.post("/api/todos/main/{main_task_id}/hide")
def hide_todo_main_task(
    main_task_id: int, request: Request
) -> dict[str, bool]:
    """Ukrywa zadanie główne w widoku, zachowując je w bazie."""
    if main_task_id < 1:
        raise HTTPException(status_code=422, detail="Nieprawidłowe ID zadania.")
    try:
        hidden = request.app.state.todo_repository.hide_main_task(main_task_id)
    except mysql.connector.Error as error:
        raise HTTPException(
            status_code=503,
            detail="Nie udało się ukryć zadania głównego.",
        ) from error
    if not hidden:
        raise HTTPException(
            status_code=404, detail="Nie znaleziono zadania głównego."
        )
    return {"hidden": True}


@app.post("/api/todos/subtasks/{subtask_id}/hide")
def hide_todo_subtask(subtask_id: int, request: Request) -> dict[str, bool]:
    """Ukrywa podzadanie w widoku, zachowując je dla statusu rodzica."""
    if subtask_id < 1:
        raise HTTPException(status_code=422, detail="Nieprawidłowe ID zadania.")
    try:
        hidden = request.app.state.todo_repository.hide_subtask(subtask_id)
    except mysql.connector.Error as error:
        raise HTTPException(
            status_code=503,
            detail="Nie udało się ukryć zadania podrzędnego.",
        ) from error
    if not hidden:
        raise HTTPException(
            status_code=404, detail="Nie znaleziono zadania podrzędnego."
        )
    return {"hidden": True}


@app.post("/api/todos/main/{main_task_id}/move")
def move_todo_main_task(
    main_task_id: int, payload: TodoMoveRequest, request: Request
) -> dict[str, bool]:
    """Przesuwa zadanie główne względem innych widocznych zadań głównych."""
    if main_task_id < 1:
        raise HTTPException(status_code=422, detail="Nieprawidłowe ID zadania.")
    try:
        moved = request.app.state.todo_repository.move_main_task(
            main_task_id, payload.direction
        )
    except mysql.connector.Error as error:
        raise HTTPException(
            status_code=503,
            detail="Nie udało się zmienić kolejności zadań głównych.",
        ) from error
    if moved is None:
        raise HTTPException(
            status_code=404, detail="Nie znaleziono widocznego zadania głównego."
        )
    return {"moved": moved}


@app.post("/api/todos/subtasks/{subtask_id}/move")
def move_todo_subtask(
    subtask_id: int, payload: TodoMoveRequest, request: Request
) -> dict[str, bool]:
    """Przesuwa podzadanie wyłącznie w obrębie jego zadania głównego."""
    if subtask_id < 1:
        raise HTTPException(status_code=422, detail="Nieprawidłowe ID zadania.")
    try:
        moved = request.app.state.todo_repository.move_subtask(
            subtask_id, payload.direction
        )
    except mysql.connector.Error as error:
        raise HTTPException(
            status_code=503,
            detail="Nie udało się zmienić kolejności zadań podrzędnych.",
        ) from error
    if moved is None:
        raise HTTPException(
            status_code=404,
            detail="Nie znaleziono widocznego zadania podrzędnego.",
        )
    return {"moved": moved}


def _read_todo_subtask_text(
    request: Request, subtask_id: int, field: str
) -> Response:
    """Zwraca treść promptu lub opisu dopiero na żądanie użytkownika."""
    try:
        value = request.app.state.todo_repository.get_subtask_text(
            subtask_id, field
        )
    except mysql.connector.Error as error:
        raise HTTPException(
            status_code=503,
            detail="Nie udało się pobrać treści zadania podrzędnego.",
        ) from error
    if value is None:
        raise HTTPException(
            status_code=404, detail="Nie znaleziono zadania podrzędnego."
        )
    return Response(content=value, media_type="text/plain; charset=utf-8")


def _update_todo_subtask_text(
    request: Request, subtask_id: int, field: str, value: str
) -> dict[str, bool]:
    """Zapisuje prompt albo opis w rekordzie podzadania."""
    try:
        updated = request.app.state.todo_repository.update_subtask_text(
            subtask_id, field, value
        )
    except mysql.connector.Error as error:
        raise HTTPException(
            status_code=503,
            detail="Nie udało się zapisać treści zadania podrzędnego.",
        ) from error
    if not updated:
        raise HTTPException(
            status_code=404, detail="Nie znaleziono zadania podrzędnego."
        )
    return {"saved": True}


@app.get("/api/todos/subtasks/{subtask_id}/prompt", response_class=Response)
def get_todo_subtask_prompt(subtask_id: int, request: Request) -> Response:
    """Pobiera prompt wybranego podzadania."""
    if subtask_id < 1:
        raise HTTPException(status_code=422, detail="Nieprawidłowe ID zadania.")
    return _read_todo_subtask_text(request, subtask_id, "prompt")


@app.put("/api/todos/subtasks/{subtask_id}/prompt")
def update_todo_subtask_prompt(
    subtask_id: int, payload: TodoTextRequest, request: Request
) -> dict[str, bool]:
    """Tworzy lub aktualizuje prompt wybranego podzadania."""
    if subtask_id < 1:
        raise HTTPException(status_code=422, detail="Nieprawidłowe ID zadania.")
    return _update_todo_subtask_text(
        request, subtask_id, "prompt", payload.value
    )


@app.get(
    "/api/todos/subtasks/{subtask_id}/description", response_class=Response
)
def get_todo_subtask_description(
    subtask_id: int, request: Request
) -> Response:
    """Pobiera opis techniczny wybranego podzadania."""
    if subtask_id < 1:
        raise HTTPException(status_code=422, detail="Nieprawidłowe ID zadania.")
    return _read_todo_subtask_text(request, subtask_id, "description")


@app.put("/api/todos/subtasks/{subtask_id}/description")
def update_todo_subtask_description(
    subtask_id: int, payload: TodoTextRequest, request: Request
) -> dict[str, bool]:
    """Tworzy lub aktualizuje opis wybranego podzadania."""
    if subtask_id < 1:
        raise HTTPException(status_code=422, detail="Nieprawidłowe ID zadania.")
    return _update_todo_subtask_text(
        request, subtask_id, "description", payload.value
    )


@app.delete("/api/todos/main/{main_task_id}", status_code=204)
def delete_todo_main_task(main_task_id: int, request: Request) -> None:
    """Trwale usuwa zadanie główne oraz jego podzadania przez CASCADE."""
    if main_task_id < 1:
        raise HTTPException(status_code=422, detail="Nieprawidłowe ID zadania.")
    try:
        deleted = request.app.state.todo_repository.delete_main_task(
            main_task_id
        )
    except mysql.connector.Error as error:
        raise HTTPException(
            status_code=503,
            detail="Nie udało się usunąć zadania głównego.",
        ) from error
    if not deleted:
        raise HTTPException(
            status_code=404, detail="Nie znaleziono zadania głównego."
        )


@app.delete("/api/todos/subtasks/{subtask_id}", status_code=204)
def delete_todo_subtask(subtask_id: int, request: Request) -> None:
    """Trwale usuwa podzadanie oraz zapisany w nim prompt i opis."""
    if subtask_id < 1:
        raise HTTPException(status_code=422, detail="Nieprawidłowe ID zadania.")
    try:
        deleted = request.app.state.todo_repository.delete_subtask(subtask_id)
    except mysql.connector.Error as error:
        raise HTTPException(
            status_code=503,
            detail="Nie udało się usunąć zadania podrzędnego.",
        ) from error
    if not deleted:
        raise HTTPException(
            status_code=404, detail="Nie znaleziono zadania podrzędnego."
        )


@app.post("/api/todos/weekly-review")
def create_weekly_todo_review(
    payload: TodoWeeklyReviewRequest, request: Request
) -> dict[str, bool | int | str | None]:
    """Tworzy zadanie tylko w poniedziałek o 10:00 czasu warszawskiego."""
    local_now = datetime.now(WARSAW_TIME_ZONE)
    if (
        local_now.weekday() != 0
        or local_now.hour != 10
        or local_now.minute != 0
    ):
        return {
            "created": False,
            "week_key": None,
            "next_check_seconds": _seconds_until_next_todo_review(local_now),
        }

    iso_year, iso_week, _ = local_now.isocalendar()
    week_key = f"{iso_year:04d}-W{iso_week:02d}"
    try:
        created = request.app.state.todo_repository.create_weekly_review(
            week_key, payload.view_names
        )
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except mysql.connector.Error as error:
        raise HTTPException(
            status_code=503,
            detail="Nie udało się utworzyć cotygodniowego zadania.",
        ) from error
    except RuntimeError as error:
        raise HTTPException(
            status_code=503,
            detail="Nie udało się potwierdzić cotygodniowego zadania.",
        ) from error
    return {
        "created": created,
        "week_key": week_key,
        "next_check_seconds": _seconds_until_next_todo_review(
            datetime.now(WARSAW_TIME_ZONE)
        ),
    }


@app.get("/api/ai-verification/jobs")
def ai_verification_jobs(
    request: Request,
    status: Literal[
        "pending", "processing", "completed", "failed", "skipped"
    ] | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
) -> dict[str, Any]:
    """Udostępnia statusy weryfikacji i szczegóły błędów asynchronicznych."""
    database_settings = request.app.state.repository.database_settings
    try:
        connection = mysql.connector.connect(**database_settings)
    except mysql.connector.Error as error:
        raise HTTPException(
            status_code=503,
            detail="Nie udało się połączyć z bazą statusów weryfikacji AI.",
        ) from error
    try:
        cursor = connection.cursor()
        try:
            if status is None:
                cursor.execute(
                    """
                    SELECT signal_id, status, last_error, last_error_type,
                           assigned_provider_id,
                           created_at_utc, updated_at_utc
                    FROM ai_verification_jobs
                    ORDER BY id DESC
                    LIMIT %s
                    """,
                    (limit,),
                )
            else:
                cursor.execute(
                    """
                    SELECT signal_id, status, last_error, last_error_type,
                           assigned_provider_id,
                           created_at_utc, updated_at_utc
                    FROM ai_verification_jobs
                    WHERE status = %s
                    ORDER BY id DESC
                    LIMIT %s
                    """,
                    (status, limit),
                )
            rows = cursor.fetchall()
        except mysql.connector.Error as error:
            raise HTTPException(
                status_code=503,
                detail="Nie udało się pobrać statusów weryfikacji AI.",
            ) from error
        finally:
            cursor.close()
    finally:
        connection.close()
    return {
        "jobs": [
            {
                "signal_id": row[0],
                "status": row[1],
                "last_error": row[2],
                "last_error_type": row[3],
                "assigned_provider_id": row[4],
                "created_at_utc": row[5],
                "updated_at_utc": row[6],
            }
            for row in rows
        ]
    }


@app.get("/api/ai-verification/jobs/{signal_id}/attempts")
def ai_verification_attempts(
    signal_id: int, request: Request
) -> dict[str, Any]:
    """Udostępnia historię prób dostawców przypisaną do sygnału."""
    database_settings = request.app.state.repository.database_settings
    try:
        connection = mysql.connector.connect(**database_settings)
    except mysql.connector.Error as error:
        raise HTTPException(
            status_code=503,
            detail="Nie udało się połączyć z historią prób weryfikacji AI.",
        ) from error
    try:
        cursor = connection.cursor()
        try:
            cursor.execute(
                """
                SELECT attempt_number, provider_id, model_id, status,
                       error_type, error_message, started_at_utc,
                       completed_at_utc, verification_status, http_status,
                       response_parsed, decision_saved
                FROM ai_verification_attempts
                WHERE signal_id = %s
                ORDER BY attempt_number, id
                """,
                (signal_id,),
            )
            rows = cursor.fetchall()
        except mysql.connector.Error as error:
            raise HTTPException(
                status_code=503,
                detail="Nie udało się pobrać historii prób weryfikacji AI.",
            ) from error
        finally:
            cursor.close()
    finally:
        connection.close()
    return {
        "signal_id": signal_id,
        "attempts": [
            {
                "attempt_number": row[0],
                "provider_id": row[1],
                "model_id": row[2],
                "status": row[3],
                "error_type": row[4],
                "error_message": row[5],
                "started_at_utc": row[6],
                "completed_at_utc": row[7],
                "verification_status": row[8],
                "http_status": row[9],
                "response_parsed": bool(row[10]),
                "decision_saved": bool(row[11]),
            }
            for row in rows
        ],
    }


@app.post("/api/ai-verification/jobs/{signal_id}/retry")
def retry_ai_verification_job(
    signal_id: int,
    request: Request,
) -> dict[str, Any]:
    """Ponownie kolejkuje wyłącznie zadanie zakończone błędem lub pominięte."""
    database_settings = request.app.state.repository.database_settings
    try:
        connection = mysql.connector.connect(**database_settings)
    except mysql.connector.Error as error:
        raise HTTPException(
            status_code=503,
            detail="Nie udało się połączyć z kolejką weryfikacji AI.",
        ) from error
    try:
        cursor = connection.cursor()
        try:
            connection.start_transaction()
            cursor.execute(
                """
                SELECT status
                FROM ai_verification_jobs
                WHERE signal_id = %s
                FOR UPDATE
                """,
                (signal_id,),
            )
            job = cursor.fetchone()
            if job is None:
                connection.rollback()
                raise HTTPException(
                    status_code=404,
                    detail="Nie znaleziono zadania dla podanego sygnału.",
                )
            if job[0] not in {"failed", "skipped"}:
                connection.rollback()
                raise HTTPException(
                    status_code=409,
                    detail="Ponowić można tylko zadanie failed albo skipped.",
                )
            cursor.execute(
                """
                UPDATE ai_verification_jobs
                SET status = 'pending', last_error = NULL,
                    last_error_type = NULL,
                    updated_at_utc = UTC_TIMESTAMP(6)
                WHERE signal_id = %s
                """,
                (signal_id,),
            )
            connection.commit()
        except mysql.connector.Error as error:
            connection.rollback()
            raise HTTPException(
                status_code=503,
                detail="Nie udało się ponownie zakolejkować weryfikacji AI.",
            ) from error
        finally:
            cursor.close()
    finally:
        connection.close()
    return {"signal_id": signal_id, "status": "pending"}


@app.get("/api/products/monitored", response_class=Response)
def monitored_products() -> Response:
    """Udostępnia monitorowi aktywne symbole bez powielania ich w C++."""
    return Response(
        content="\n".join(get_monitored_symbols()),
        media_type="text/plain; charset=utf-8",
    )


@app.get("/api/daily-sentences", response_class=Response)
def daily_sentence_pool(request: Request) -> Response:
    """Udostępnia pulę sentencji do losowania po stronie aplikacji C++."""
    try:
        sentences = fetch_daily_sentences(
            request.app.state.repository.database_settings
        )
    except mysql.connector.Error as error:
        raise HTTPException(
            status_code=503,
            detail="Nie udało się pobrać puli sentencji dnia.",
        ) from error
    return Response(
        content="\n".join(sentences),
        media_type="text/plain; charset=utf-8",
    )


@app.get("/api/products/open", response_class=Response)
def open_products() -> Response:
    """Udostępnia tylko instrumenty z otwartą sesją, oszczędzając zapytania."""
    return Response(
        content="\n".join(get_open_symbols(datetime.now(timezone.utc))),
        media_type="text/plain; charset=utf-8",
    )


def _process_chat_gpt6_btcusd_candle(
    request: Request,
    candle: CandleRecord,
    now_utc: datetime,
    *,
    enqueue_notifications: bool,
) -> None:
    """Ocenia BTC/USD niezależnie od innych strategii dla zamkniętej świecy."""
    repository = request.app.state.repository
    source_timestamp = int(candle.datetime.astimezone(timezone.utc).timestamp())
    state_prefix = "chat_gpt6_btcusd"
    strategy = getattr(request.app.state, f"{state_prefix}_strategy", None)
    storage = getattr(request.app.state, f"{state_prefix}_storage", None)
    if strategy is None or storage is None:
        return
    last_processed = getattr(
        request.app.state,
        f"{state_prefix}_last_processed_timestamp",
        None,
    )
    if last_processed is not None and candle.datetime.astimezone(
        timezone.utc
    ) <= last_processed:
        return
    try:
        if repository.has_algorithm_evaluation(
            CHAT_GPT6_BTCUSD_DATABASE_SYMBOL,
            CHAT_GPT6_BTCUSD_STRATEGY_NAME,
            source_timestamp,
        ):
            setattr(
                request.app.state,
                f"{state_prefix}_last_processed_timestamp",
                candle.datetime.astimezone(timezone.utc),
            )
            return

        candles = repository.fetch_recent_candle_history(
            CHAT_GPT6_BTCUSD_DATABASE_SYMBOL,
            CHAT_GPT6_BTCUSD_HISTORY_LIMIT,
            candle.datetime.astimezone(timezone.utc),
        )
        if not candles or candles[-1]["timestamp_utc"] != candle.datetime.astimezone(
            timezone.utc
        ):
            logger.error(
                "Historia BTC/USD nie zawiera świecy Chat-gpt6 %s.",
                candle.datetime.isoformat(),
            )
            return

        result = strategy.evaluate(candles, now=now_utc)
        if str(result.get("signal", "")).upper() in {"LONG", "SHORT"}:
            last_signal_timestamp = (
                repository.fetch_recent_algorithm_signal_timestamp(
                    CHAT_GPT6_BTCUSD_DATABASE_SYMBOL,
                    CHAT_GPT6_BTCUSD_STRATEGY_NAME,
                    source_timestamp,
                    CHAT_GPT6_BTCUSD_COOLDOWN_MINUTES * 60,
                )
            )
            if last_signal_timestamp is not None:
                result = strategy.evaluate(
                    candles,
                    now=now_utc,
                    last_signal_timestamp=last_signal_timestamp,
                )
        storage.save(
            result,
            len(candles),
            enqueue_notification=(
                enqueue_notifications and CHAT_GPT6_BTCUSD_BEEP_ENABLED
            ),
        )
        setattr(
            request.app.state,
            f"{state_prefix}_last_processed_timestamp",
            candle.datetime.astimezone(timezone.utc),
        )
    except (mysql.connector.Error, RuntimeError, ValueError):
        logger.exception(
            "Nie udało się przetworzyć świecy BTC/USD dla Chat-gpt6."
        )


def _process_claude_btcusd_candle(
    request: Request,
    candle: CandleRecord,
    now_utc: datetime,
    *,
    enqueue_notifications: bool,
) -> None:
    """Ocenia BTC/USD strategią Claude i zapisuje wynik przez wspólne API."""
    repository = request.app.state.repository
    candle_timestamp = candle.datetime.astimezone(timezone.utc)
    source_timestamp = int(candle_timestamp.timestamp())
    state_prefix = "claude_btcusd"
    try:
        last_processed = getattr(
            request.app.state,
            f"{state_prefix}_last_processed_timestamp",
            None,
        )
        if last_processed is not None and candle_timestamp <= last_processed:
            return
        if repository.has_algorithm_evaluation(
            CLAUDE_BTCUSD_DATABASE_SYMBOL,
            CLAUDE_BTCUSD_STRATEGY_NAME,
            source_timestamp,
        ):
            setattr(
                request.app.state,
                f"{state_prefix}_last_processed_timestamp",
                candle_timestamp,
            )
            return

        candles = repository.fetch_recent_candle_history(
            CLAUDE_BTCUSD_DATABASE_SYMBOL,
            CLAUDE_BTCUSD_HISTORY_LIMIT,
            candle_timestamp,
        )
        if not candles or candles[-1]["timestamp_utc"] != candle_timestamp:
            logger.error(
                "Historia BTC/USD nie zawiera świecy Claude %s.",
                candle_timestamp.isoformat(),
            )
            return

        strategy = getattr(
            request.app.state,
            f"{state_prefix}_strategy",
            claude_btcusd_strategy,
        )
        storage = getattr(
            request.app.state,
            f"{state_prefix}_storage",
            claude_btcusd_storage,
        )
        result = strategy.evaluate(candles, now=now_utc)
        if str(result.get("signal", "")).upper() in {"LONG", "SHORT"}:
            last_signal_timestamp = (
                repository.fetch_recent_algorithm_signal_timestamp(
                    CLAUDE_BTCUSD_DATABASE_SYMBOL,
                    CLAUDE_BTCUSD_STRATEGY_NAME,
                    source_timestamp,
                    CLAUDE_BTCUSD_COOLDOWN_MINUTES * 60,
                )
            )
            if last_signal_timestamp is not None:
                result = strategy.evaluate(
                    candles,
                    now=now_utc,
                    last_signal_timestamp=last_signal_timestamp,
                )
        storage.save(
            result,
            len(candles),
            enqueue_notification=(
                enqueue_notifications and CLAUDE_BTCUSD_BEEP_ENABLED
            ),
        )
        setattr(
            request.app.state,
            f"{state_prefix}_last_processed_timestamp",
            candle_timestamp,
        )
    except (mysql.connector.Error, RuntimeError, ValueError):
        logger.exception("Nie udało się przetworzyć świecy BTC/USD dla Claude.")


def _process_human_reference_candle(
    request: Request,
    symbol: str,
    candle_open_time: datetime,
    now_utc: datetime,
    *,
    source: Literal["legacy", "ibkr"],
) -> int:
    """Ocenia zamkniętą świecę przez obie strategie wzorcowe bez AI.

    Args:
        request: Żądanie API z repozytorium i stanem aplikacji.
        symbol: Symbol skonfigurowanego instrumentu.
        candle_open_time: Czas otwarcia ocenianej świecy M1.
        now_utc: Bieżący czas UTC.
        source: Tabela, do której zapisano świecę.

    Returns:
        Liczbę nowo zapisanych sygnałów LONG/SHORT.

    Raises:
        ValueError: Gdy historia świec zawiera nieprawidłowe dane.
        mysql.connector.Error: Gdy odczyt lub zapis bazy się nie powiedzie.
    """
    candle_open_time = candle_open_time.astimezone(timezone.utc)
    if (
        symbol in HUMAN_REFERENCE_EXCLUDED_SYMBOLS
        or not is_monitored_product(symbol)
        or candle_open_time + timedelta(minutes=1) > now_utc
        or not request.app.state.repository._is_market_open(
            symbol, candle_open_time
        )
    ):
        return 0

    repository = request.app.state.repository
    source_timestamp = int(candle_open_time.timestamp())
    pending_strategies = []
    for strategy_name, strategy, history_count in (
        (
            HUMAN_RANDOM_STRATEGY_NAME,
            human_random_strategy,
            HUMAN_RANDOM_HISTORY_COUNT,
        ),
        (
            HUMAN_SIMPLE_STRATEGY_NAME,
            human_simple_strategy,
            HUMAN_SIMPLE_HISTORY_COUNT,
        ),
    ):
        if not repository.has_algorithm_evaluation(
            symbol, strategy_name, source_timestamp
        ):
            pending_strategies.append((strategy_name, strategy, history_count))
    if not pending_strategies:
        return 0

    candle_history = repository.fetch_recent_human_candle_history(
        symbol,
        max(history_count for _, _, history_count in pending_strategies),
        candle_open_time,
        source=source,
    )
    if (
        not candle_history
        or candle_history[-1]["timestamp_utc"] != candle_open_time
    ):
        logger.error(
            "Historia %s nie zawiera świecy %s; pominięto algorytmy wzorcowe.",
            symbol,
            candle_open_time.isoformat(),
        )
        return 0

    candles = [
        human_package.Candle.from_mapping(candle)
        for candle in candle_history
    ]
    signal_count = 0
    for strategy_name, strategy, history_count in pending_strategies:
        if strategy_name == HUMAN_RANDOM_STRATEGY_NAME:
            directions = strategy.evaluate(candles[-1])
        else:
            directions = strategy.evaluate(candles)

        close_time = candle_open_time + timedelta(minutes=1)
        signals = [
            {
                "signal": direction,
                "price": candles[-1].close,
                "timestamp": close_time.isoformat().replace("+00:00", "Z"),
                "candle_open_epoch": source_timestamp,
                "signal_parameters": {
                    "instrument": symbol,
                    "strategy": strategy_name,
                    "reference_algorithm": True,
                },
            }
            for direction in directions
        ]
        if repository.save_algorithm_signals(
            symbol,
            strategy_name,
            signals,
            min(history_count, len(candles)),
            source_timestamp=source_timestamp,
            record_evaluation=True,
            save_signal=True,
            save_signal_potential=True,
            enqueue_notification=False,
        ):
            signal_count += len(signals)
    return signal_count


def _process_claude_eurusd_candle(
    request: Request,
    candle: IBKRCandleRecord,
    now_utc: datetime,
    *,
    enqueue_notifications: bool,
) -> tuple[int, bool]:
    """Ocenia zamkniętą świecę EUR/USD strategią Claude i zapisuje wynik osobno.

    Args:
        request: Żądanie API z repozytorium i stanem aplikacji.
        candle: Zamknięta świeca IBKR EUR/USD.
        now_utc: Czas UTC używany do walidacji zamknięcia i aktualności świecy.
        enqueue_notifications: Czy nowy sygnał może utworzyć powiadomienie.

    Returns:
        Liczbę nowych sygnałów kwalifikujących się do powiadomienia oraz
        informację, czy ewaluacja zakończyła się błędem.
    """
    repository = request.app.state.repository
    candle_timestamp = candle.datetime.astimezone(timezone.utc)
    source_timestamp = int(candle_timestamp.timestamp())
    state_prefix = "claude_eurusd"
    last_processed = getattr(
        request.app.state,
        f"{state_prefix}_last_processed_timestamp",
        None,
    )
    if last_processed is not None and candle_timestamp <= last_processed:
        return 0, False

    try:
        if repository.has_algorithm_evaluation(
            "EUR/USD",
            CLAUDE_EURUSD_STRATEGY_NAME,
            source_timestamp,
        ):
            setattr(
                request.app.state,
                f"{state_prefix}_last_processed_timestamp",
                candle_timestamp,
            )
            return 0, False

        candles = repository.fetch_recent_candle_history(
            "EUR/USD",
            CLAUDE_EURUSD_HISTORY_LIMIT,
            candle_timestamp,
        )
        if not candles or candles[-1]["timestamp_utc"] != candle_timestamp:
            logger.error(
                "Historia EUR/USD nie zawiera świecy Claude %s.",
                candle_timestamp.isoformat(),
            )
            return 0, True

        strategy_candles = [
            {**row, "datetime_utc": row["timestamp_utc"]}
            for row in candles
        ]
        strategy = ClaudeEURUSDStrategy()
        strategy.warm_up(strategy_candles[:-1])
        last_signal_timestamp = (
            repository.fetch_recent_algorithm_signal_timestamp(
                "EUR/USD",
                CLAUDE_EURUSD_STRATEGY_NAME,
                source_timestamp,
                CLAUDE_EURUSD_COOLDOWN_MINUTES * 60,
            )
        )
        if last_signal_timestamp is not None:
            strategy.last_signal_time = datetime.fromtimestamp(
                last_signal_timestamp, timezone.utc
            )

        result = strategy.generate_signal(strategy_candles, now=now_utc)
        if "indicator_error" in (result.get("blocked_by") or []):
            raise RuntimeError(
                "Strategia Claude EUR/USD nie obliczyła wskaźników."
            )

        direction = str(result.get("signal", "")).upper()
        signal_records = []
        if direction in {"LONG", "SHORT"}:
            close_timestamp = candle_timestamp + timedelta(minutes=1)
            price = result.get("price")
            if price is None:
                raise ValueError(
                    "Wynik Claude EUR/USD nie zawiera ceny sygnału."
                )
            reasons = result.get("reasons") or []
            signal_parameters = {
                "price": float(price),
                "signal": direction,
                "timestamp": int(close_timestamp.timestamp()),
                "instrument": "EUR/USD",
                "reason": "; ".join(str(reason) for reason in reasons),
                "setup": result.get("setup"),
                "score": result.get("score"),
                "tp_price": result.get("tp_price"),
                "sl_price": result.get("sl_price"),
            }
            signal_records.append(
                {
                    "signal": direction,
                    "price": float(price),
                    "timestamp": close_timestamp.isoformat(),
                    "candle_open_epoch": source_timestamp,
                    "signal_parameters": signal_parameters,
                }
            )

        saved = repository.save_algorithm_signals(
            "EUR/USD",
            CLAUDE_EURUSD_STRATEGY_NAME,
            signal_records,
            len(candles),
            source_timestamp=source_timestamp,
            record_evaluation=True,
            save_signal=True,
            enqueue_notification=(
                enqueue_notifications and CLAUDE_EURUSD_BEEP_ENABLED
            ),
        )
        setattr(
            request.app.state,
            f"{state_prefix}_last_processed_timestamp",
            candle_timestamp,
        )
        return (
            int(
                saved
                and direction in {"LONG", "SHORT"}
                and CLAUDE_EURUSD_BEEP_ENABLED
            ),
            False,
        )
    except Exception:
        # Błąd strategii Claude nie może przerwać przetwarzania świecy ani
        # blokować zapisu stanu strategii ChatGPT EUR/USD.
        logger.exception(
            "Nie udało się przetworzyć świecy EUR/USD dla Claude."
        )
        return 0, True


def _process_closed_strategy_candle(
    request: Request,
    candle: CandleRecord,
    now_utc: datetime,
    *,
    enqueue_notifications: bool,
) -> None:
    """Ocenia zamkniętą świecę dla strategii USD/MXN, USD/JPY lub BTC/USD.

    Args:
        request: Żądanie API z repozytorium i strategiami w stanie aplikacji.
        candle: Zapisana świeca M1.
        now_utc: Bieżący czas UTC używany do sprawdzenia, czy świeca jest zamknięta.
        enqueue_notifications: Czy nowe sygnały mogą dodać powiadomienie do outboxa.

    Raises:
        mysql.connector.Error: Gdy odczyt lub zapis w bazie się nie powiedzie.
        RuntimeError: Gdy historia strategii nie zawiera ocenianej świecy.
        ValueError: Gdy strategia odrzuci dane świecy lub wynik.
    """
    repository = request.app.state.repository
    candle_timestamp = candle.datetime.astimezone(timezone.utc)
    if (
        candle.symbol
        not in {
            USDMXN_DATABASE_SYMBOL,
            USDJPY_DATABASE_SYMBOL,
            BTCUSD_DATABASE_SYMBOL,
        }
        or candle_timestamp + timedelta(minutes=1) > now_utc
        or not repository._is_market_open(candle.symbol, candle_timestamp)
    ):
        return

    if candle.symbol == BTCUSD_DATABASE_SYMBOL:
        _process_chat_gpt6_btcusd_candle(
            request,
            candle,
            now_utc,
            enqueue_notifications=enqueue_notifications,
        )
        _process_claude_btcusd_candle(
            request,
            candle,
            now_utc,
            enqueue_notifications=enqueue_notifications,
        )
        state_prefix = "grok45_btcusd"
        source_timestamp = int(candle_timestamp.timestamp())
        last_processed = getattr(
            request.app.state,
            f"{state_prefix}_last_processed_timestamp",
            None,
        )
        if last_processed is not None and candle_timestamp <= last_processed:
            return
        if repository.has_algorithm_evaluation(
            BTCUSD_DATABASE_SYMBOL,
            BTCUSD_STRATEGY_NAME,
            source_timestamp,
        ):
            setattr(
                request.app.state,
                f"{state_prefix}_last_processed_timestamp",
                candle_timestamp,
            )
            return

        candles = repository.fetch_recent_candle_history(
            BTCUSD_DATABASE_SYMBOL,
            BTCUSD_HISTORY_LIMIT,
            candle_timestamp,
        )
        if not candles or candles[-1]["timestamp_utc"] != candle_timestamp:
            logger.error(
                "Historia BTC/USD nie zawiera właśnie zapisanej świecy %s.",
                candle_timestamp.isoformat(),
            )
            return

        strategy = getattr(
            request.app.state,
            f"{state_prefix}_strategy",
            btcusd_strategy,
        )
        storage = getattr(
            request.app.state,
            f"{state_prefix}_storage",
            btcusd_storage,
        )
        result = strategy.evaluate(candles, now=now_utc)
        if str(result.get("signal", "")).upper() in {"LONG", "SHORT"}:
            last_signal_timestamp = (
                repository.fetch_recent_algorithm_signal_timestamp(
                    BTCUSD_DATABASE_SYMBOL,
                    BTCUSD_STRATEGY_NAME,
                    source_timestamp,
                    BTCUSD_COOLDOWN_SECONDS,
                )
            )
            if last_signal_timestamp is not None:
                result = strategy.evaluate(
                    candles,
                    now=now_utc,
                    last_signal_timestamp=last_signal_timestamp,
                )
        storage.save(
            result,
            len(candles),
            enqueue_notification=(
                enqueue_notifications and BTCUSD_BEEP_ENABLED
            ),
        )
        setattr(
            request.app.state,
            f"{state_prefix}_last_processed_timestamp",
            candle_timestamp,
        )
        return

    if candle.symbol == USDMXN_DATABASE_SYMBOL:
        strategy_specs = (
            (
                "usdmxn",
                USDMXN_STRATEGY_NAME,
                USDMXN_HISTORY_LIMIT,
                usdmxn_strategy,
                usdmxn_storage,
                USDMXN_BEEP_ENABLED,
            ),
            (
                "grok45_usdmxn",
                GROK45_USDMXN_STRATEGY_NAME,
                GROK45_USDMXN_HISTORY_LIMIT,
                grok45_usdmxn_strategy,
                grok45_usdmxn_storage,
                GROK45_USDMXN_BEEP_ENABLED,
            ),
        )
        pending_strategies = []
        source_timestamp = int(candle_timestamp.timestamp())
        for (
            state_prefix,
            algorithm_name,
            history_limit,
            default_strategy,
            default_storage,
            beep_enabled,
        ) in strategy_specs:
            last_processed = getattr(
                request.app.state,
                f"{state_prefix}_last_processed_timestamp",
                None,
            )
            if last_processed is not None and candle_timestamp <= last_processed:
                continue
            if repository.has_algorithm_evaluation(
                USDMXN_DATABASE_SYMBOL,
                algorithm_name,
                source_timestamp,
            ):
                setattr(
                    request.app.state,
                    f"{state_prefix}_last_processed_timestamp",
                    candle_timestamp,
                )
                continue
            pending_strategies.append(
                (
                    state_prefix,
                    history_limit,
                    getattr(
                        request.app.state,
                        f"{state_prefix}_strategy",
                        default_strategy,
                    ),
                    getattr(
                        request.app.state,
                        f"{state_prefix}_storage",
                        default_storage,
                    ),
                    beep_enabled,
                )
            )

        if not pending_strategies:
            return
        history_limit = max(spec[1] for spec in pending_strategies)
        candles = repository.fetch_recent_candle_history(
            USDMXN_DATABASE_SYMBOL,
            history_limit,
            candle_timestamp,
        )
        if not candles or candles[-1]["timestamp_utc"] != candle_timestamp:
            logger.error(
                "Historia USD/MXN nie zawiera właśnie zapisanej świecy %s; "
                "pominięto obie ewaluacje.",
                candle_timestamp.isoformat(),
            )
            return

        strategy_error = None
        for (
            state_prefix,
            _history_limit,
            strategy,
            storage,
            beep_enabled,
        ) in pending_strategies:
            try:
                result = strategy.evaluate(candles, now=now_utc)
                storage.save(
                    result,
                    len(candles),
                    enqueue_notification=(
                        enqueue_notifications and beep_enabled
                    ),
                )
                setattr(
                    request.app.state,
                    f"{state_prefix}_last_processed_timestamp",
                    candle_timestamp,
                )
            except (mysql.connector.Error, ValueError) as error:
                logger.exception(
                    "Nie udało się wykonać strategii %s dla świecy USD/MXN %s.",
                    state_prefix,
                    candle_timestamp.isoformat(),
                )
                if strategy_error is None:
                    strategy_error = error
        if strategy_error is not None:
            raise strategy_error
        return

    state_prefix = "usdjpy"
    last_processed = getattr(
        request.app.state,
        f"{state_prefix}_last_processed_timestamp",
        None,
    )
    if last_processed is not None and candle_timestamp <= last_processed:
        return
    source_timestamp = int(candle_timestamp.timestamp())
    strategy = getattr(request.app.state, f"{state_prefix}_strategy", usdjpy_strategy)
    storage = getattr(request.app.state, f"{state_prefix}_storage", usdjpy_storage)
    if repository.has_algorithm_evaluation(
        USDJPY_DATABASE_SYMBOL,
        USDJPY_STRATEGY_NAME,
        source_timestamp,
    ):
        setattr(
            request.app.state,
            f"{state_prefix}_last_processed_timestamp",
            candle_timestamp,
        )
        return

    candles = repository.fetch_recent_candle_history(
        USDJPY_DATABASE_SYMBOL,
        USDJPY_HISTORY_LIMIT,
        candle_timestamp,
    )
    if not candles or candles[-1]["timestamp_utc"] != candle_timestamp:
        logger.error(
            "Historia USD/JPY nie zawiera właśnie zapisanej świecy %s.",
            candle_timestamp.isoformat(),
        )
        raise RuntimeError("Historia USD/JPY nie zawiera świecy do ewaluacji.")
    result = strategy.evaluate(candles, now=now_utc)
    storage.save(
        result,
        len(candles),
        enqueue_notification=enqueue_notifications and USDJPY_BEEP_ENABLED,
    )
    setattr(
        request.app.state,
        f"{state_prefix}_last_processed_timestamp",
        candle_timestamp,
    )


@app.post("/api/candles/ibkr", response_class=Response)
def save_ibkr_candle(candle: IBKRCandleRecord, request: Request) -> Response:
    """Zapisuje świecę IBKR i uruchamia strategie dla zamkniętej świecy.

    Args:
        candle: Zweryfikowana świeca aktywnego instrumentu przesłana przez IBKR.
        request: Żądanie udostępniające repozytorium bazy danych aplikacji.

    Returns:
        Dwie linie tekstu: status zapisu świecy (1 albo 0) i liczba nowych
        sygnałów do powiadomienia.

    Raises:
        HTTPException: Gdy żądanie dotyczy nieobsługiwanego instrumentu.
    """
    if not is_monitored_product(candle.symbol):
        raise HTTPException(
            status_code=422,
            detail=f"Instrument {candle.symbol} nie jest skonfigurowany.",
        )
    if active_candle_source() is CandleSource.CTRADER:
        return _store_ibkr_candle_for_comparison(candle, request)
    return _process_live_ibkr_candle(candle, request)


def _store_ibkr_candle_for_comparison(
    candle: IBKRCandleRecord, request: Request
) -> Response:
    """Zapisuje świecę IBKR bez uruchamiania strategii (źródłem jest cTrader).

    Otwarte transakcje IBKR nadal są liczone na świecach IBKR.

    Args:
        candle: Zweryfikowana świeca IBKR.
        request: Żądanie udostępniające repozytorium.

    Returns:
        Status zapisu i zero nowych sygnałów (format jak dla zwykłej świecy).

    Raises:
        HTTPException: 503, gdy zapis do bazy się nie powiedzie.
    """
    try:
        saved, _signals = request.app.state.repository.save_ibkr_candle(candle)
    except mysql.connector.Error as error:
        logger.error(
            "Błąd MySQL podczas zapisu świecy IBKR %s: %s", candle.symbol, error
        )
        raise HTTPException(
            status_code=503,
            detail="Nie udało się zapisać świecy w bazie MySQL.",
        ) from error
    return Response(
        content=f"{int(saved)}\n0\n", media_type="text/plain; charset=utf-8"
    )


def _process_ctrader_candle(candle: CTraderCandleRecord) -> int:
    """Uruchamia istniejące strategie dla nowej świecy cTrader.

    Args:
        candle: Zamknięta świeca zapisana już w tabeli cTrader.

    Returns:
        Liczba nowych sygnałów wymagających dźwięku.

    Raises:
        HTTPException: Gdy potok strategii odrzuci świecę.
    """
    strategy_candle = IBKRCandleRecord(
        symbol=strategy_symbol(candle.symbol),
        datetime=candle.datetime,
        open=candle.open,
        high=candle.high,
        low=candle.low,
        close=candle.close,
        volume=candle.volume,
        bid=candle.bid,
        ask=candle.ask,
    )
    response = _process_live_ibkr_candle(
        strategy_candle,
        SimpleNamespace(app=app),
        save_candle=app.state.repository.save_ctrader_signals,
    )
    if response.status_code != 200:
        logger.warning(
            "cTrader: strategie dla %s zakończone częściowym błędem.",
            candle.symbol,
        )
    lines = response.body.decode("utf-8").split()
    return int(lines[-1]) if lines else 0


@app.post("/api/candles/ibkr/verify", response_class=Response)
def verify_ibkr_candle(candle: IBKRCandleRecord, request: Request) -> Response:
    """Potwierdza dokładny zapis świecy po niejednoznacznej odpowiedzi HTTP.

    Args:
        candle: Świeca, której zapis w bazie ma zostać sprawdzony.
        request: Żądanie udostępniające repozytorium bazy danych.

    Returns:
        Tekst ``1`` dla zgodnego rekordu lub ``0`` w przeciwnym razie.

    Raises:
        HTTPException: Gdy symbol nie jest skonfigurowanym instrumentem.
        mysql.connector.Error: Gdy nie można odczytać rekordu z bazy.
    """
    if not is_monitored_product(candle.symbol):
        raise HTTPException(
            status_code=422,
            detail=f"Instrument {candle.symbol} nie jest skonfigurowany.",
        )
    candle_exists = request.app.state.repository.has_ibkr_candle(candle)
    return Response(
        content="1\n" if candle_exists else "0\n",
        media_type="text/plain; charset=utf-8",
    )


@app.get("/api/candles/ibkr/latest", response_class=Response)
def fetch_latest_ibkr_candle_time(
    request: Request,
    symbol: str = Query(min_length=1, max_length=32),
) -> Response:
    """Zwraca epokę najnowszej zapisanej świecy dla jednego instrumentu.

    Args:
        request: Żądanie udostępniające repozytorium bazy danych.
        symbol: Skonfigurowany symbol instrumentu.

    Returns:
        Znacznik Unix UTC lub ``0``, jeśli baza nie ma jeszcze świecy.

    Raises:
        HTTPException: Gdy symbol nie jest skonfigurowanym instrumentem.
        mysql.connector.Error: Gdy odczyt bazy danych się nie powiedzie.
    """
    if not is_monitored_product(symbol):
        raise HTTPException(
            status_code=422,
            detail=f"Instrument {symbol} nie jest skonfigurowany.",
        )
    latest_time = (
        request.app.state.repository.fetch_latest_ibkr_candle_time(symbol)
    )
    latest_timestamp = (
        int(latest_time.timestamp()) if latest_time is not None else 0
    )
    return Response(
        content=f"{latest_timestamp}\n",
        media_type="text/plain; charset=utf-8",
    )


@app.post("/api/candles/ibkr/batch", response_class=Response)
def save_ibkr_candle_batch(
    batch: IBKRCandleBatch, request: Request
) -> Response:
    """Zapisuje paczkę świec IBKR i od razu potwierdza jej zapis.

    Args:
        batch: Zweryfikowana paczka świec jednego lub wielu instrumentów.
        request: Żądanie udostępniające repozytorium bazy.

    Returns:
        Liczbę unikalnych świec przekazanych do zapisu, w formacie tekstowym.

    Raises:
        HTTPException: Gdy paczka zawiera nieobsługiwany instrument.
        mysql.connector.Error: Gdy zapis do bazy danych się nie powiedzie.
    """
    unsupported_symbols = sorted(
        {
            candle.symbol
            for candle in batch.candles
            if not is_monitored_product(candle.symbol)
        }
    )
    if unsupported_symbols:
        raise HTTPException(
            status_code=422,
            detail=(
                "Nie skonfigurowano instrumentów: "
                + ", ".join(unsupported_symbols)
            ),
        )
    saved_candle_count = request.app.state.repository.save_ibkr_candles(
        batch.candles
    )
    return Response(
        content=f"{saved_candle_count}\n",
        media_type="text/plain; charset=utf-8",
    )


def _process_live_ibkr_candle(
    candle: IBKRCandleRecord,
    request: Request,
    save_candle: Callable[..., tuple[bool, int]] | None = None,
) -> Response:
    """Przetwarza istniejące strategie dla zamkniętej świecy aktywnego brokera.

    Args:
        candle: Zamknięta świeca.
        request: Obiekt z ``app.state`` (strategie i repozytorium).
        save_candle: Zapis świecy i sygnałów; domyślnie zapis IBKR.

    Returns:
        Tekst ``status zapisu`` i ``liczba sygnałów``.

    Raises:
        HTTPException: Gdy świecy nie da się przyjąć.
    """
    if not is_monitored_product(candle.symbol):
        raise HTTPException(
            status_code=422,
            detail=f"Instrument {candle.symbol} nie jest skonfigurowany.",
        )
    if not request.app.state.repository._is_market_open(
        candle.symbol,
        candle.datetime.astimezone(timezone.utc)
    ):
        return Response(content="0\n0\n", media_type="text/plain; charset=utf-8")

    xauusd_error = False
    claude_xauusd_error = False
    claude_usdjpy_error = False
    claude_eurusd_error = False
    saved_candle_count = 0
    signal_save_count = 0
    try:
        with strategy_lock:
            if not request.app.state.strategy_ready:
                recovered_strategy = copy.deepcopy(
                    request.app.state.eurusd_strategy
                )
                candle_history = (
                    request.app.state.repository.fetch_candle_history(
                        "EUR/USD"
                    )
                )
                recovered_strategy.warm_up(candle_history)
                request.app.state.eurusd_strategy = recovered_strategy
                request.app.state.grok45_v2_candles = (
                    _grok45_candles_from_history(candle_history)
                )
                request.app.state.strategy_ready = True
            current_strategy = request.app.state.eurusd_strategy
            updated_strategy = copy.deepcopy(current_strategy)
            signal = None
            updated_grok45_v2_candles = (
                request.app.state.grok45_v2_candles
            )
            grok45_v2_signal = None
            if candle.symbol == "EUR/USD":
                candle_timestamp = candle.datetime.astimezone(timezone.utc)
                signal = updated_strategy.process_candle(
                    Candle(
                        timestamp=candle_timestamp,
                        open=float(candle.open),
                        high=float(candle.high),
                        low=float(candle.low),
                        close=float(candle.close),
                        volume=(
                            float(candle.volume)
                            if candle.volume is not None
                            else None
                        ),
                    )
                )
                current_minute = datetime.now(timezone.utc).replace(
                    second=0, microsecond=0
                )
                if (
                    candle_timestamp < current_minute
                    and (
                        not updated_grok45_v2_candles
                        or candle_timestamp.timestamp()
                        > updated_grok45_v2_candles[-1].timestamp
                    )
                ):
                    updated_grok45_v2_candles = [
                        *updated_grok45_v2_candles,
                        Grok45Candle(
                            timestamp=int(candle_timestamp.timestamp()),
                            open=float(candle.open),
                            high=float(candle.high),
                            low=float(candle.low),
                            close=float(candle.close),
                            volume=(
                                float(candle.volume)
                                if candle.volume is not None
                                else 0.0
                            ),
                        ),
                    ][-GROK45_ANALYSIS_WINDOW:]
                    grok45_v2_signal = _generate_grok45_v2_signal(
                        updated_grok45_v2_candles
                    )
            save = save_candle or request.app.state.repository.save_ibkr_candle
            saved_candle, signal_save_count = save(
                candle, signal, grok45_v2_signal
            )
            new_gap_count = 0
            saved_candle_count = int(saved_candle)
            signal_save_count = int(signal_save_count)
            now_utc = datetime.now(timezone.utc)
            _process_human_reference_candle(
                request,
                candle.symbol,
                candle.datetime,
                now_utc,
                source="ibkr",
            )
            if (
                candle.symbol == "EUR/USD"
                and saved_candle_count
                and candle.datetime.astimezone(timezone.utc)
                    + timedelta(minutes=1)
                    <= now_utc
            ):
                claude_eurusd_signal_count, claude_eurusd_error = (
                    _process_claude_eurusd_candle(
                        request,
                        candle,
                        now_utc,
                        enqueue_notifications=True,
                    )
                )
                signal_save_count += claude_eurusd_signal_count
            if (
                candle.symbol == USDJPY_DATABASE_SYMBOL
                and saved_candle_count
                and candle.datetime.astimezone(timezone.utc)
                    + timedelta(minutes=1)
                    <= datetime.now(timezone.utc)
            ):
                try:
                    claude_usdjpy_result = _run_claude_usdjpy_strategy(
                        candle.datetime.astimezone(timezone.utc)
                    )
                    if claude_usdjpy_result is not None:
                        claude_usdjpy_signal, sound_enabled = (
                            claude_usdjpy_result
                        )
                        if (
                            claude_usdjpy_signal in {"LONG", "SHORT"}
                            and sound_enabled
                        ):
                            signal_save_count += 1
                except ClaudeUSDJPYStrategyError:
                    logger.exception(
                        "Błąd strategii Claude USD/JPY po zapisaniu świecy."
                    )
                    claude_usdjpy_error = True
            if candle.symbol == "GER30":
                candle_timestamp = candle.datetime.astimezone(timezone.utc)
                current_minute = datetime.now(timezone.utc).replace(
                    second=0, microsecond=0
                )
                last_dax_candle = getattr(
                    request.app.state, "dax40_last_processed_timestamp", None
                )
                last_chat_dax_candle = getattr(
                    request.app.state,
                    "chat_dax40_last_processed_timestamp",
                    None,
                )
                chat_dax_strategy = getattr(
                    request.app.state, "chat_dax40_strategy", None
                )
                chat_dax_storage = getattr(
                    request.app.state, "chat_dax40_storage", None
                )
                process_claude_dax = (
                    last_dax_candle is None or candle_timestamp > last_dax_candle
                )
                process_chat_dax = (
                    chat_dax_strategy is not None
                    and chat_dax_storage is not None
                    and (
                        last_chat_dax_candle is None
                        or candle_timestamp > last_chat_dax_candle
                    )
                )
                if (
                    candle_timestamp < current_minute
                    and (process_claude_dax or process_chat_dax)
                ):
                    dax_candles, dax_signal_state = (
                        request.app.state.dax40_storage.load_context(
                            limit=CHAT_DAX40_HISTORY_LIMIT
                        )
                    )
                    if (
                        dax_candles
                        and dax_candles[-1]["timestamp_utc"] == candle_timestamp
                    ):
                        if process_claude_dax:
                            dax_signal = request.app.state.dax40_strategy.evaluate(
                                dax_candles,
                                now=datetime.now(timezone.utc),
                                last_signal_time=dax_signal_state["last_signal_time"],
                                signals_today=dax_signal_state["signals_today"],
                                orb_directions_today=dax_signal_state.get(
                                    "orb_directions_today", []
                                ),
                            )
                            dax_signal_saved = (
                                request.app.state.dax40_storage.save_signal(
                                    dax_signal, len(dax_candles)
                                )
                            )
                            if dax_signal_saved and DAX40_BEEP_ENABLED:
                                signal_save_count += 1
                            request.app.state.dax40_last_processed_timestamp = (
                                candle_timestamp
                            )
                        if process_chat_dax:
                            chat_dax_signal = chat_dax_strategy.evaluate(
                                dax_candles,
                                now=datetime.now(timezone.utc),
                            )
                            chat_dax_signal_saved = chat_dax_storage.save(
                                chat_dax_signal,
                                len(dax_candles),
                            )
                            if chat_dax_signal_saved and CHAT_DAX40_BEEP_ENABLED:
                                signal_save_count += 1
                            request.app.state.chat_dax40_last_processed_timestamp = (
                                candle_timestamp
                            )
            _process_closed_strategy_candle(
                request,
                candle,
                datetime.now(timezone.utc),
                enqueue_notifications=True,
            )
            if (
                candle.symbol == "ES"
                and saved_candle_count
                and candle.datetime.astimezone(timezone.utc)
                    + timedelta(minutes=1) <= datetime.now(timezone.utc)
            ):
                candle_timestamp = candle.datetime.astimezone(timezone.utc)
                if _run_sp500_strategy(candle_timestamp):
                    signal_save_count += 1
            if (
                candle.symbol == "XAU/USD"
                and saved_candle_count
                and candle.datetime.astimezone(timezone.utc)
                    + timedelta(minutes=1) <= datetime.now(timezone.utc)
            ):
                try:
                    xauusd_result = _run_xauusd_strategy(
                        candle.datetime.astimezone(timezone.utc)
                    )
                    if xauusd_result is not None:
                        xauusd_signal, sound_enabled = xauusd_result
                        if xauusd_signal in {"LONG", "SHORT"} and sound_enabled:
                            signal_save_count += 1
                            Thread(
                                target=play_alert,
                                kwargs={"number_of_beeps": 2, "duration_ms": 100},
                                daemon=True,
                            ).start()
                except Exception:
                    # Backend: także nieoczekiwany błąd procesu nie cofa zapisanej świecy.
                    logger.exception("Błąd strategii XAUUSD po zapisaniu świecy.")
                    xauusd_error = True
                try:
                    claude_xauusd_result = _run_claude_xauusd_strategy(
                        candle.datetime.astimezone(timezone.utc)
                    )
                    if claude_xauusd_result is not None:
                        claude_xauusd_signal, claude_sound_enabled = (
                            claude_xauusd_result
                        )
                        if (
                            claude_xauusd_signal in {"LONG", "SHORT"}
                            and claude_sound_enabled
                        ):
                            signal_save_count += 1
                except Exception:
                    logger.exception(
                        "Błąd strategii Claude XAU/USD po zapisaniu świecy."
                    )
                    claude_xauusd_error = True
            request.app.state.eurusd_strategy = updated_strategy
            request.app.state.grok45_v2_candles = (
                updated_grok45_v2_candles
            )
    except mysql.connector.Error as error:
        if saved_candle_count:
            logger.exception(
                "Błąd MySQL po zapisaniu świecy IBKR %s (%s).",
                candle.symbol,
                candle.datetime.isoformat(),
            )
            return Response(
                status_code=503,
                content=(
                    f"IBKR_PARTIAL\n{saved_candle_count}\n{signal_save_count}"
                ),
                media_type="text/plain; charset=utf-8",
            )
        logger.error(
            "Błąd MySQL podczas zapisu świecy IBKR %s (%s): %s",
            candle.symbol,
            candle.datetime.isoformat(),
            error,
        )
        raise HTTPException(
            status_code=503,
            detail="Nie udało się zapisać świecy w bazie MySQL.",
        ) from error
    except ValueError as error:
        if saved_candle_count:
            logger.exception(
                "Błąd przetwarzania po zapisaniu świecy IBKR %s (%s).",
                candle.symbol,
                candle.datetime.isoformat(),
            )
            return Response(
                status_code=503,
                content=(
                    f"IBKR_PARTIAL\n{saved_candle_count}\n{signal_save_count}"
                ),
                media_type="text/plain; charset=utf-8",
            )
        raise HTTPException(
            status_code=409,
            detail="Świeca jest nieprawidłowa lub nie zachowuje kolejności czasu.",
        ) from error
    except SP500StrategyError as error:
        logger.error("Błąd strategii S&P 500 po zapisaniu świecy: %s", error)
        return Response(
            status_code=503,
            content=(
                f"SP500_PARTIAL\n{saved_candle_count}\n{signal_save_count}"
            ),
            media_type="text/plain; charset=utf-8",
        )
    except Exception:
        if saved_candle_count == 0:
            raise
        logger.exception(
            "Błąd przetwarzania strategii po zapisaniu świecy IBKR %s (%s).",
            candle.symbol,
            candle.datetime.isoformat(),
        )
        return Response(
            status_code=503,
            content=(
                f"IBKR_PARTIAL\n{saved_candle_count}\n{signal_save_count}"
            ),
            media_type="text/plain; charset=utf-8",
        )

    return Response(
        content=f"{saved_candle_count}\n{signal_save_count}\n",
        media_type="text/plain; charset=utf-8",
        headers={
            name: "1"
            for name, enabled in (
                ("X-XAUUSD-Strategy-Error", xauusd_error),
                ("X-Claude-XAUUSD-Strategy-Error", claude_xauusd_error),
                ("X-Claude-USDJPY-Strategy-Error", claude_usdjpy_error),
                ("X-Claude-EURUSD-Strategy-Error", claude_eurusd_error),
            )
            if enabled
        } or None,
    )


@app.post("/api/candles", response_class=Response)
def save_candle(candle: CandleRecord, request: Request) -> Response:
    """Zapisuje świecę Twelve Data i ocenia ją algorytmami wzorcowymi.

    Args:
        candle: Zweryfikowana świeca odebrana ze starszego źródła danych.
        request: Żądanie udostępniające repozytorium MySQL.

    Returns:
        Liczbę wykrytych luk oraz zero powiadomień dźwiękowych.

    Raises:
        HTTPException: Gdy symbol nie jest obsługiwany lub zapis się nie uda.
    """
    if not is_monitored_product(candle.symbol):
        raise HTTPException(
            status_code=422,
            detail=f"Instrument {candle.symbol} nie jest skonfigurowany.",
        )
    if not request.app.state.repository._is_market_open(
        candle.symbol,
        candle.datetime.astimezone(timezone.utc),
    ):
        return Response(content="0\n0", media_type="text/plain; charset=utf-8")
    try:
        new_gap_count, _saved_count, _latest_time, _signal_count = (
            request.app.state.repository.save_candle(candle)
        )
    except mysql.connector.Error as error:
        raise HTTPException(
            status_code=503,
            detail="Nie udało się zapisać świecy legacy w bazie MySQL.",
        ) from error
    except ValueError as error:
        raise HTTPException(
            status_code=409,
            detail="Świeca legacy jest nieprawidłowa.",
        ) from error
    # Przy źródle cTrader strategie nie korzystają ze starszych świec.
    if active_candle_source() is CandleSource.IBKR:
        _process_human_reference_candle(
            request,
            candle.symbol,
            candle.datetime,
            datetime.now(timezone.utc),
            source="legacy",
        )
    return Response(
        content=f"{new_gap_count}\n0",
        media_type="text/plain; charset=utf-8",
    )


@app.get("/api/candles/analysis", response_class=Response)
def analysis_candles(
    request: Request,
    limit: int = Query(ge=1, le=GROK45_ANALYSIS_WINDOW),
) -> Response:
    """Zwraca świece EUR/USD do analizy w formacie TSV z czasem Unix."""
    try:
        rows = request.app.state.repository.fetch_latest_analysis_candles(limit)
    except mysql.connector.Error as error:
        raise HTTPException(
            status_code=503,
            detail="Nie udało się pobrać świec do analizy Grok-45.",
        ) from error
    return Response(
        content="\n".join("\t".join(row) for row in rows),
        media_type="text/tab-separated-values; charset=utf-8",
    )


@app.get("/api/candles/prompt-history", response_class=Response)
def prompt_candle_history(
    request: Request,
    symbol: str = Query(min_length=1, max_length=32),
    limit: int = Query(default=1000, ge=1, le=1000),
) -> Response:
    """Udostępnia zamknięte świece M1 do budowania kontekstu prompta C++."""
    try:
        candles = request.app.state.repository.fetch_prompt_candle_history(
            symbol, limit
        )
    except mysql.connector.Error as error:
        raise HTTPException(
            status_code=503,
            detail="Nie udało się pobrać świec do kontekstu prompta.",
        ) from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error

    lines = ["timestamp_utc\topen\thigh\tlow\tclose\tgap_before"]
    lines.extend(
        "\t".join(
            (
                str(candle["timestamp_utc"]),
                candle["open"],
                candle["high"],
                candle["low"],
                candle["close"],
                "1" if candle["gap_before"] else "0",
            )
        )
        for candle in candles
    )
    return Response(
        content="\n".join(lines),
        media_type="text/tab-separated-values; charset=utf-8",
    )


@app.post("/api/signals/grok45", response_class=Response)
def save_grok45_signal(
    signal: Grok45SignalRecord, request: Request
) -> Response:
    """Zapisuje sygnał Grok-45 i zwraca 1 tylko dla nowego wpisu."""
    try:
        signal_was_saved = request.app.state.repository.save_grok45_signal(signal)
    except mysql.connector.Error as error:
        raise HTTPException(
            status_code=503,
            detail="Nie udało się zapisać sygnału Grok-45 w bazie MySQL.",
        ) from error
    except (OverflowError, OSError, ValueError) as error:
        raise HTTPException(
            status_code=422,
            detail="Czas lub parametry sygnału Grok-45 są nieprawidłowe.",
        ) from error
    return Response(
        content="1" if signal_was_saved else "0",
        media_type="text/plain; charset=utf-8",
    )


def _process_candle_batch_strategies(
    request: Request,
    batch: CandleBatch,
) -> None:
    """Ocenia świece z zapisanej paczki poza obsługą żądania HTTP.

    Args:
        request: Żądanie udostępniające stan i repozytorium aplikacji.
        batch: Zapisana paczka świec do oceny w kolejności czasu.

    Returns:
        None.

    Raises:
        mysql.connector.Error: Gdy sprawdzenie rynku lub zapis sygnału zawiedzie.
        ValueError: Gdy dane świecy nie mogą zostać wykorzystane przez strategię.
        RuntimeError: Gdy strategia nie może ocenić zapisanej świecy.
    """
    # Przy źródle cTrader paczki IBKR służą tylko do porównań.
    if active_candle_source() is CandleSource.CTRADER:
        return
    try:
        with strategy_lock:
            batch_claude_usdjpy_candles = sorted(
                (
                    candle
                    for candle in batch.candles
                    if candle.symbol == USDJPY_DATABASE_SYMBOL
                ),
                key=lambda candle: candle.datetime.astimezone(timezone.utc),
            )
            claude_usdjpy_open_times = []
            for candle in batch_claude_usdjpy_candles:
                candle_open_time = candle.datetime.astimezone(timezone.utc)
                if (
                    candle_open_time + timedelta(minutes=1)
                    > datetime.now(timezone.utc)
                    or not request.app.state.repository._is_market_open(
                        USDJPY_DATABASE_SYMBOL, candle_open_time
                    )
                ):
                    continue
                claude_usdjpy_open_times.append(candle_open_time)
            if claude_usdjpy_open_times:
                try:
                    _run_claude_usdjpy_batch(claude_usdjpy_open_times)
                except ClaudeUSDJPYStrategyError:
                    logger.exception(
                        "Nie udało się ocenić paczki świec USD/JPY przez Claude."
                    )

            batch_strategy_candles = sorted(
                (
                    candle
                    for candle in batch.candles
                    if candle.symbol
                    in {
                        USDMXN_DATABASE_SYMBOL,
                        USDJPY_DATABASE_SYMBOL,
                        BTCUSD_DATABASE_SYMBOL,
                    }
                ),
                key=lambda candle: (
                    candle.symbol,
                    candle.datetime.astimezone(timezone.utc),
                ),
            )
            for candle in batch_strategy_candles:
                _process_closed_strategy_candle(
                    request,
                    candle,
                    datetime.now(timezone.utc),
                    enqueue_notifications=False,
                )

            batch_xauusd_candles = sorted(
                (
                    candle
                    for candle in batch.candles
                    if candle.symbol == "XAU/USD"
                ),
                key=lambda candle: candle.datetime.astimezone(timezone.utc),
            )
            for candle in batch_xauusd_candles:
                candle_open_time = candle.datetime.astimezone(timezone.utc)
                if (
                    candle_open_time + timedelta(minutes=1)
                    > datetime.now(timezone.utc)
                    or not request.app.state.repository._is_market_open(
                        "XAU/USD", candle_open_time
                    )
                ):
                    continue
                for strategy_name, strategy_runner in (
                    ("Chat-gpt6/XAUUSDStrategyV1", _run_xauusd_strategy),
                    (
                        "Claude-sonnet55/XAUUSDStrategyV1",
                        _run_claude_xauusd_strategy,
                    ),
                ):
                    try:
                        strategy_runner(candle_open_time)
                    except XAUUSDStrategyError:
                        logger.exception(
                            "Nie udało się ocenić świecy XAU/USD %s przez %s.",
                            candle_open_time.isoformat(),
                            strategy_name,
                        )

            for candle in sorted(
                batch.candles,
                key=lambda item: (
                    item.symbol,
                    item.datetime.astimezone(timezone.utc),
                ),
            ):
                _process_human_reference_candle(
                    request,
                    candle.symbol,
                    candle.datetime,
                    datetime.now(timezone.utc),
                    source="legacy",
                )
    except mysql.connector.Error:
        logger.exception(
            "Błąd bazy danych podczas oceny strategii dla paczki świec."
        )
        raise
    except ValueError:
        logger.exception(
            "Nieprawidłowe dane podczas oceny strategii dla paczki świec."
        )
        raise
    except RuntimeError:
        logger.exception(
            "Nie udało się ocenić jednej lub więcej strategii dla paczki świec."
        )
        raise


class CandleStrategyBatchWorker:
    """Trwale kolejkuje paczki i ocenia je kolejno w tle.

    Oczekujące zadania pozostają w MySQL po restarcie API. Po udanej ocenie
    usuwany jest duży JSON paczki, a błędne zadania pozostają do diagnostyki.
    """

    def __init__(
        self,
        repository: MarketDataRepository,
        application: FastAPI,
    ) -> None:
        """Przygotowuje worker korzystający z bazy i stanu API.

        Args:
            repository: Repozytorium udostępniające ustawienia MySQL.
            application: Aplikacja zawierająca strategie i ich stan.

        Returns:
            None.
        """
        self._database_settings = repository.database_settings
        self._application = application
        self._stop_event = Event()
        self._thread = Thread(
            target=self._run,
            name="candle-strategy-batch",
            daemon=True,
        )

    def start(self) -> None:
        """Uruchamia wątek pobierający oczekujące paczki z MySQL.

        Returns:
            None.

        Raises:
            RuntimeError: Gdy wątek roboczy był już wcześniej uruchomiony.
        """
        self._thread.start()

    def enqueue(self, batch: CandleBatch) -> None:
        """Zapisuje paczkę jako trwałe zadanie oczekujące w MySQL.

        Args:
            batch: Zapisana paczka świec do późniejszej oceny.

        Returns:
            None.

        Raises:
            mysql.connector.Error: Gdy zapis zadania do MySQL się nie powiedzie.
        """
        connection = mysql.connector.connect(**self._database_settings)
        try:
            cursor = connection.cursor()
            try:
                cursor.execute(
                    """
                    INSERT INTO candle_strategy_batch_jobs (batch_payload)
                    VALUES (%s)
                    """,
                    (batch.model_dump_json(),),
                )
                connection.commit()
            finally:
                cursor.close()
        finally:
            connection.close()

    def stop(self) -> None:
        """Zatrzymuje odpytywanie MySQL i czeka do 35 sekund na bieżącą ocenę.

        Returns:
            None.
        """
        self._stop_event.set()
        self._thread.join(timeout=SP500_PROCESS_TIMEOUT_SECONDS + 5)
        if self._thread.is_alive():
            logger.error(
                "Wątek ocen strategii nie zakończył pracy; "
                "zadanie zostanie odzyskane po upływie czasu dzierżawy."
            )

    def process_next_job(self) -> bool:
        """Przetwarza jedno zadanie i zwraca, czy kolejka miała wpis.

        Returns:
            ``True`` dla pobranego zadania albo ``False`` dla pustej kolejki.

        Raises:
            mysql.connector.Error: Gdy odczyt lub aktualizacja kolejki zawiedzie.
        """
        job = self._claim_next_job()
        if job is None:
            return False
        job_id, batch_payload = job
        try:
            batch = CandleBatch.model_validate_json(batch_payload)
            request = Request(
                {
                    "type": "http",
                    "app": self._application,
                    "method": "POST",
                    "path": "/api/candles/batch",
                    "headers": [],
                }
            )
            _process_candle_batch_strategies(request, batch)
        except Exception as error:
            logger.exception(
                "Nie udało się ocenić paczki świec z zadania %s.", job_id
            )
            self._mark_job_failed(job_id, str(error))
        else:
            self._mark_job_completed(job_id)
        return True

    def _claim_next_job(self) -> tuple[int, str] | None:
        """Atomowo przejmuje najstarszą paczkę oczekującą.

        Returns:
            Identyfikator i JSON zadania albo ``None``, gdy kolejka jest pusta.

        Raises:
            mysql.connector.Error: Gdy nie można przejąć zadania w MySQL.
        """
        connection = mysql.connector.connect(**self._database_settings)
        try:
            cursor = connection.cursor()
            try:
                connection.start_transaction()
                cursor.execute(
                    """
                    SELECT id, batch_payload
                    FROM candle_strategy_batch_jobs
                    WHERE status = 'pending'
                    ORDER BY created_at_utc, id
                    LIMIT 1
                    FOR UPDATE SKIP LOCKED
                    """
                )
                job = cursor.fetchone()
                if job is None:
                    connection.rollback()
                    return None
                cursor.execute(
                    """
                    UPDATE candle_strategy_batch_jobs
                    SET status = 'processing',
                        attempts = attempts + 1,
                        updated_at_utc = UTC_TIMESTAMP(6)
                    WHERE id = %s AND status = 'pending'
                    """,
                    (job[0],),
                )
                connection.commit()
                payload = job[1]
                if isinstance(payload, bytes):
                    payload = payload.decode("utf-8")
                if isinstance(payload, dict):
                    payload = json.dumps(payload, ensure_ascii=False)
                return int(job[0]), str(payload)
            finally:
                cursor.close()
        finally:
            connection.close()

    def _mark_job_completed(self, job_id: int) -> None:
        """Oznacza ocenioną paczkę jako zakończoną i usuwa jej duży payload.

        Args:
            job_id: Identyfikator przetworzonego zadania.

        Returns:
            None.

        Raises:
            mysql.connector.Error: Gdy aktualizacja statusu w MySQL zawiedzie.
        """
        self._update_job_status(job_id, "completed", None)

    def _mark_job_failed(self, job_id: int, error_message: str) -> None:
        """Zachowuje błąd oceny paczki, aby nie ukryć utraconego wyniku.

        Args:
            job_id: Identyfikator zadania, którego ocena się nie powiodła.
            error_message: Szczegóły błędu przeznaczone do diagnostyki.

        Returns:
            None.

        Raises:
            mysql.connector.Error: Gdy zapis błędu w MySQL się nie powiedzie.
        """
        self._update_job_status(job_id, "failed", error_message[:4000])

    def _update_job_status(
        self,
        job_id: int,
        status: str,
        error_message: str | None,
    ) -> None:
        """Zapisuje końcowy status zadania i zwalnia połączenie z bazą.

        Args:
            job_id: Identyfikator zadania.
            status: Końcowy status zadania.
            error_message: Opis błędu albo ``None`` po poprawnej ocenie.

        Returns:
            None.

        Raises:
            mysql.connector.Error: Gdy aktualizacja statusu w MySQL zawiedzie.
        """
        connection = mysql.connector.connect(**self._database_settings)
        try:
            cursor = connection.cursor()
            try:
                cursor.execute(
                    """
                    UPDATE candle_strategy_batch_jobs
                    SET status = %s,
                        last_error = %s,
                        batch_payload = IF(
                            %s = 'completed', NULL, batch_payload
                        ),
                        updated_at_utc = UTC_TIMESTAMP(6)
                    WHERE id = %s AND status = 'processing'
                    """,
                    (status, error_message, status, job_id),
                )
                connection.commit()
            finally:
                cursor.close()
        finally:
            connection.close()

    def _run(self) -> None:
        """Odpytuje trwałą kolejkę i jawnie loguje błędy infrastruktury.

        Returns:
            None.
        """
        while not self._stop_event.is_set():
            try:
                processed_job = self.process_next_job()
            except mysql.connector.Error:
                logger.exception("Błąd bazy danych w kolejce ocen strategii.")
                processed_job = False
            self._stop_event.wait(
                0 if processed_job else CANDLE_STRATEGY_POLL_INTERVAL_SECONDS
            )


@app.post("/api/candles/batch", response_class=Response)
def save_candle_batch(batch: CandleBatch, request: Request) -> Response:
    """Zapisuje paczkę świec legacy i ocenia je algorytmami wzorcowymi.

    Args:
        batch: Zweryfikowana paczka świec z klienta.
        request: Żądanie udostępniające repozytorium i stan aplikacji.

    Returns:
        Liczbę zapisanych świec i ich najnowszy czas.

    Raises:
        HTTPException: Gdy instrument jest nieobsługiwany lub zapis się nie powiedzie.
    """
    unsupported_symbols = sorted(
        {
            candle.symbol
            for candle in batch.candles
            if not is_monitored_product(candle.symbol)
        }
    )
    if unsupported_symbols:
        raise HTTPException(
            status_code=422,
            detail=(
                "Nie skonfigurowano instrumentów: "
                + ", ".join(unsupported_symbols)
            ),
        )
    try:
        _, saved_candle_count, latest_saved_time, _ = (
            request.app.state.repository.save_candles(batch.candles)
        )
    except mysql.connector.Error as error:
        raise HTTPException(
            status_code=503,
            detail="Nie udało się zapisać świec w bazie MySQL.",
        ) from error
    except ValueError as error:
        raise HTTPException(
            status_code=409,
            detail="Świeca jest nieprawidłowa lub nie zachowuje kolejności czasu.",
        ) from error
    now_utc = datetime.now(timezone.utc)
    for candle in sorted(
        batch.candles,
        key=lambda item: (
            item.symbol,
            item.datetime.astimezone(timezone.utc),
        ),
    ):
        _process_human_reference_candle(
            request,
            candle.symbol,
            candle.datetime,
            now_utc,
            source="legacy",
        )
    return Response(
        content=f"{saved_candle_count}\n{latest_saved_time}",
        media_type="text/plain; charset=utf-8",
    )


@app.get("/api/candles/missing", response_class=Response)
def missing_candles(
    request: Request,
    symbol: str = Query(min_length=1, max_length=32, pattern=r"^[A-Z0-9./_-]+$"),
) -> Response:
    """Zwraca status bazy i do 1000 najnowszych brakujących minut dla symbolu."""
    if not is_monitored_product(symbol):
        raise HTTPException(
            status_code=422,
            detail=f"Instrument {symbol} nie jest skonfigurowany.",
        )
    try:
        has_existing_candles, missing_times, total_missing_count = (
            request.app.state.repository.fetch_missing_candle_times(
                symbol, MAX_BACKFILL_CANDLES
            )
        )
    except mysql.connector.Error as error:
        raise HTTPException(
            status_code=503,
            detail="Nie udało się sprawdzić brakujących świec w bazie MySQL.",
        ) from error

    report_lines = [
        "1" if has_existing_candles else "0",
        str(total_missing_count),
    ]
    report_lines.extend(missing_times)
    return Response(
        content="\n".join(report_lines),
        media_type="text/plain; charset=utf-8",
    )


@app.get("/api/candles/report", response_class=Response)
def candle_report(
    request: Request,
    page: int = Query(ge=0, le=1000000),
) -> Response:
    """Zwraca stronę 20 najnowszych świec jako TSV z flagą kolejnej strony."""
    try:
        rows, has_next_page = request.app.state.repository.fetch_candle_page(page)
    except mysql.connector.Error as error:
        raise HTTPException(
            status_code=503,
            detail="Nie udało się odczytać świec z bazy MySQL.",
        ) from error

    report_lines = ["1" if has_next_page else "0"]
    report_lines.extend("\t".join(row) for row in rows)
    return Response(
        content="\n".join(report_lines),
        media_type="text/tab-separated-values; charset=utf-8",
    )


@app.get("/api/candles/ibkr/report", response_class=Response)
def ibkr_candle_report(
    request: Request,
    page: int = Query(ge=0, le=1000000),
) -> Response:
    """Zwraca stronę 20 najnowszych świec z tabeli IBKR."""
    try:
        rows, has_next_page = request.app.state.repository.fetch_ibkr_candle_page(
            page
        )
    except mysql.connector.Error as error:
        raise HTTPException(
            status_code=503,
            detail="Nie udało się odczytać świec IBKR z bazy MySQL.",
        ) from error

    report_lines = ["1" if has_next_page else "0"]
    report_lines.extend("\t".join(row) for row in rows)
    return Response(
        content="\n".join(report_lines),
        media_type="text/tab-separated-values; charset=utf-8",
    )


@app.get("/api/candles/ctrader/report/options", response_class=Response)
def ctrader_candle_report_options(request: Request) -> Response:
    """Zwraca instrumenty i interwały dostępne wyłącznie w tabeli cTrader.

    Args:
        request: Żądanie zawierające repozytorium bazy danych aplikacji.

    Returns:
        Odpowiedź TSV z parami symbol–interwał.

    Raises:
        HTTPException: Gdy MySQL nie może odczytać opcji filtrów.
    """
    try:
        filter_options = (
            request.app.state.repository.fetch_ctrader_candle_filter_options()
        )
    except mysql.connector.Error as error:
        raise HTTPException(
            status_code=503,
            detail="Nie udało się odczytać filtrów świec cTrader z bazy MySQL.",
        ) from error

    report_lines = [
        f"{symbol}\t{timeframe}"
        for symbol, timeframe in filter_options
    ]
    return Response(
        content="\n".join(report_lines),
        media_type="text/tab-separated-values; charset=utf-8",
    )


@app.get("/api/candles/ctrader/report", response_class=Response)
def ctrader_candle_report(
    request: Request,
    page: int = Query(ge=0, le=1000000),
    symbol: str | None = Query(default=None, min_length=1, max_length=32),
    timeframe: str | None = Query(default=None, min_length=1, max_length=16),
) -> Response:
    """Zwraca stronę świec cTrader z flagą kolejnej strony.

    Args:
        request: Żądanie zawierające repozytorium bazy danych aplikacji.
        page: Numer strony liczony od zera.
        symbol: Opcjonalny filtr symbolu cTrader.
        timeframe: Opcjonalny filtr interwału cTrader.

    Returns:
        Odpowiedź TSV z wierszami świec cTrader.

    Raises:
        HTTPException: Gdy MySQL nie może odczytać świec.
    """
    try:
        rows, has_next_page = (
            request.app.state.repository.fetch_ctrader_candle_page(
                page, symbol, timeframe
            )
        )
    except mysql.connector.Error as error:
        raise HTTPException(
            status_code=503,
            detail="Nie udało się odczytać świec cTrader z bazy MySQL.",
        ) from error

    report_lines = ["1" if has_next_page else "0"]
    report_lines.extend("\t".join(row) for row in rows)
    return Response(
        content="\n".join(report_lines),
        media_type="text/tab-separated-values; charset=utf-8",
    )


@app.get("/api/candles/comparison/sources", response_class=Response)
def candle_comparison_sources() -> Response:
    """Zwraca katalog źródeł, z którymi można zestawić świece IBKR."""
    report_lines = [
        "\t".join(
            (
                source_id,
                source["name"],
                "1" if source["has_bid_ask"] else "0",
                "1" if source["volume_comparable"] else "0",
            )
        )
        for source_id, source in CANDLE_COMPARISON_SOURCES.items()
    ]
    return Response(
        content="\n".join(report_lines),
        media_type="text/tab-separated-values; charset=utf-8",
    )


@app.get("/api/candles/comparison/instruments", response_class=Response)
def candle_comparison_instruments(
    request: Request,
    source: str = Query(min_length=1, max_length=64),
) -> Response:
    """Zwraca symbole, dla których istnieją unikalne dopasowane świece."""
    if source not in CANDLE_COMPARISON_SOURCES:
        raise HTTPException(
            status_code=404,
            detail="Wybrane źródło porównania nie jest obsługiwane.",
        )

    try:
        instruments = (
            request.app.state.repository.fetch_candle_comparison_instruments(
                source
            )
        )
    except mysql.connector.Error as error:
        raise HTTPException(
            status_code=503,
            detail="Nie udało się odczytać instrumentów zestawienia z bazy MySQL.",
        ) from error

    return Response(
        content="\n".join(instruments),
        media_type="text/plain; charset=utf-8",
    )


@app.get("/api/candles/comparison/report", response_class=Response)
def candle_comparison_report(
    request: Request,
    source: str = Query(min_length=1, max_length=64),
    page: int = Query(ge=0, le=1000000),
    instrument: str | None = Query(default=None, min_length=1, max_length=32),
) -> Response:
    """Zwraca różnice dla świec IBKR i wybranego źródła danych."""
    if source not in CANDLE_COMPARISON_SOURCES:
        raise HTTPException(
            status_code=404,
            detail="Wybrane źródło porównania nie jest obsługiwane.",
        )

    try:
        rows, has_next_page = (
            request.app.state.repository.fetch_candle_comparison_page(
                page, source, instrument
            )
        )
    except mysql.connector.Error as error:
        raise HTTPException(
            status_code=503,
            detail="Nie udało się odczytać zestawienia świec z bazy MySQL.",
        ) from error

    report_lines = ["1" if has_next_page else "0"]
    report_lines.extend(
        "\t".join(row)
        for row in rows
    )
    return Response(
        content="\n".join(report_lines),
        media_type="text/tab-separated-values; charset=utf-8",
    )


@app.get("/api/candles/filtered-report", response_class=Response)
def filtered_candle_report(
    request: Request,
    start_date: date,
    end_date: date,
    page: int = Query(ge=0, le=1000000),
) -> Response:
    """Zwraca stronę 10 świec z wybranego, obustronnie włącznego zakresu dat."""
    if end_date < start_date:
        raise HTTPException(
            status_code=422,
            detail="Data końcowa nie może być wcześniejsza niż data początkowa.",
        )

    try:
        rows, has_next_page = request.app.state.repository.fetch_filtered_candle_page(
            start_date, end_date, page
        )
    except mysql.connector.Error as error:
        raise HTTPException(
            status_code=503,
            detail="Nie udało się odczytać świec z bazy MySQL.",
        ) from error

    report_lines = ["1" if has_next_page else "0"]
    report_lines.extend("\t".join(row) for row in rows)
    return Response(
        content="\n".join(report_lines),
        media_type="text/tab-separated-values; charset=utf-8",
    )


@app.get("/api/prompts/verification/registry", response_class=Response)
def verification_prompt_registry(request: Request) -> Response:
    """Zwraca wiersze algorytm × dostawca AI z aktualnie przypisaną wersją.

    Format wiersza (pola zakodowane procentowo, rozdzielone tabulatorem):
    V, id algorytmu, nazwa algorytmu, id dostawcy, nazwa dostawcy,
    id promptu, id wersji, numer wersji, przypisana (1/0).
    Dla pary bez przypisania id promptu oznacza domyślną rodzinę algorytmu,
    a pola ID wersji i numeru są puste.
    """
    try:
        rows = request.app.state.repository.fetch_verification_prompt_registry()
    except (mysql.connector.Error, AIVerificationError) as error:
        raise HTTPException(
            status_code=503,
            detail="Nie udało się pobrać rejestru promptów z MySQL.",
        ) from error
    lines = []
    for row in rows:
        assigned = row.version_id is not None
        values = (
            "V",
            str(row.algorithm_id),
            row.algorithm_name,
            row.provider_id,
            row.provider_label,
            "" if row.prompt_id is None else str(row.prompt_id),
            str(row.version_id) if assigned else "",
            str(row.version) if assigned else "",
            "1" if assigned else "0",
        )
        lines.append("\t".join(quote(value, safe="") for value in values))
    return Response(
        content="\n".join(lines),
        media_type="text/tab-separated-values; charset=utf-8",
    )


@app.get("/api/prompts/verification/pair-versions", response_class=Response)
def verification_prompt_pair_versions(
    algorithm_id: int, provider_id: str, request: Request
) -> Response:
    """Zwraca wersje promptu dostępne wyłącznie dla wskazanej pary.

    Wiersz: W, id wersji, numer wersji, bieżąca (1/0); od najnowszej.
    Ta trasa musi być zadeklarowana przed trasami z {prompt_type}/{prompt_id}.
    """
    if algorithm_id < 1:
        raise HTTPException(status_code=422, detail="Nieprawidłowe ID algorytmu.")
    try:
        choices = (
            request.app.state.repository
            .fetch_verification_prompt_pair_versions(algorithm_id, provider_id)
        )
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except (mysql.connector.Error, AIVerificationError) as error:
        raise HTTPException(
            status_code=503,
            detail="Nie udało się pobrać wersji promptu z MySQL.",
        ) from error
    lines = [
        "\t".join(
            quote(value, safe="")
            for value in (
                "W",
                str(record.version_id),
                str(record.version),
                "1" if record.version_id == choices.current_version_id else "0",
            )
        )
        for record in choices.versions
    ]
    return Response(
        content="\n".join(lines),
        media_type="text/tab-separated-values; charset=utf-8",
    )


@app.put(
    "/api/prompts/verification/assignments",
    response_class=Response,
)
def assign_verification_prompt_version(
    assignment: VerificationPromptPairAssignmentRequest,
    request: Request,
) -> Response:
    """Zmienia wersję promptu wyłącznie dla jednej pary algorytm + dostawca AI.

    Trasa jest deklarowana przed PUT /api/prompts/{prompt_type}/{prompt_id};
    w przeciwnym razie FastAPI dopasowałby ją do tamtej i zwrócił HTTP 422
    (segment "assignments" nie jest liczbą, a w treści brak pola "content").
    """
    try:
        request.app.state.repository.assign_verification_prompt_version(
            assignment.algorithm_id,
            assignment.provider_id,
            assignment.prompt_version_id,
        )
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except mysql.connector.Error as error:
        raise HTTPException(
            status_code=503,
            detail="Nie udało się zmienić przypisania promptu.",
        ) from error
    return Response(content="ok", media_type="text/plain")


@app.put(
    "/api/prompts/verification/assignments/bulk",
    response_class=Response,
)
def assign_verification_prompt_versions(
    assignment: VerificationPromptBulkAssignmentRequest,
    request: Request,
) -> Response:
    """Przypisuje jedną wersję promptu wskazanym parom atomowo."""
    try:
        updated_count = (
            request.app.state.repository.assign_verification_prompt_versions(
                [
                    (pair.algorithm_id, pair.provider_id)
                    for pair in assignment.pairs
                ],
                assignment.prompt_version_id,
            )
        )
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except mysql.connector.Error as error:
        raise HTTPException(
            status_code=503,
            detail="Nie udało się atomowo zmienić przypisań promptów.",
        ) from error
    return Response(
        content=str(updated_count), media_type="text/plain"
    )


@app.get(
    "/api/prompts/verification/versions/{version_id}",
    response_class=Response,
)
def verification_prompt_version_content(
    version_id: int, request: Request
) -> Response:
    """Zwraca niezmienną treść wskazanej wersji promptu weryfikującego."""
    if version_id < 1:
        raise HTTPException(status_code=422, detail="Nieprawidłowe ID wersji.")
    try:
        content = (
            request.app.state.repository
            .fetch_verification_prompt_version_content(version_id)
        )
    except mysql.connector.Error as error:
        raise HTTPException(
            status_code=503,
            detail="Nie udało się odczytać promptu z MySQL.",
        ) from error
    if content is None:
        raise HTTPException(status_code=404, detail="Nie znaleziono wersji.")
    return Response(
        content=quote(content, safe=""),
        media_type="text/plain; charset=utf-8",
    )


@app.post(
    "/api/prompts/verification/versions",
    response_class=Response,
    status_code=201,
)
def create_verification_prompt_version(
    version: VerificationPromptVersionRequest, request: Request
) -> Response:
    """Tworzy nową wersję promptu; opcjonalnie przypisuje ją jednej parze."""
    try:
        version_id, created = (
            request.app.state.repository.create_verification_prompt_version(
                version.base_version_id,
                version.content,
                version.bump,
                version.algorithm_id,
                version.provider_id,
            )
        )
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except mysql.connector.Error as error:
        raise HTTPException(
            status_code=503,
            detail="Nie udało się zapisać nowej wersji promptu.",
        ) from error
    return Response(
        content=f"{version_id}\t{created}", media_type="text/plain"
    )


@app.get("/api/prompts/{prompt_type}/registry", response_class=Response)
def prompt_registry(
    prompt_type: Literal["algorithm", "verification"],
    request: Request,
) -> Response:
    """Zwraca algorytmy i dostępne ID z wybranego rejestru promptów."""
    try:
        algorithms, prompt_ids = (
            request.app.state.repository.fetch_prompt_registry(prompt_type)
        )
    except mysql.connector.Error as error:
        raise HTTPException(
            status_code=503,
            detail="Nie udało się pobrać rejestru promptów z MySQL.",
        ) from error
    lines = []
    for row in algorithms:
        values = (
            "A",
            str(row[0]),
            str(row[1]),
            str(row[2]),
            "" if row[3] is None else str(row[3]),
            str(row[4]),
            "" if row[5] is None else str(row[5]),
        )
        lines.append("\t".join(quote(value, safe="") for value in values))
    lines.extend(
        "\t".join(("P", str(prompt_id)))
        for prompt_id in prompt_ids
    )
    return Response(
        content="\n".join(lines),
        media_type="text/tab-separated-values; charset=utf-8",
    )


@app.get(
    "/api/prompts/{prompt_type}/{prompt_id}",
    response_class=Response,
)
def prompt_content(
    prompt_type: Literal["algorithm", "verification"],
    prompt_id: int,
    request: Request,
) -> Response:
    """Zwraca aktualną treść promptu w formie kodowanej procentowo."""
    if prompt_id < 1:
        raise HTTPException(status_code=422, detail="Nieprawidłowe ID promptu.")
    try:
        content = request.app.state.repository.fetch_prompt_content(
            prompt_type, prompt_id
        )
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except mysql.connector.Error as error:
        raise HTTPException(
            status_code=503,
            detail="Nie udało się odczytać promptu z MySQL.",
        ) from error
    if content is None:
        raise HTTPException(status_code=404, detail="Nie znaleziono promptu.")
    return Response(
        content=quote(content, safe=""),
        media_type="text/plain; charset=utf-8",
    )


@app.post(
    "/api/prompts/{prompt_type}",
    response_class=Response,
    status_code=201,
)
def create_prompt(
    prompt_type: Literal["algorithm", "verification"],
    prompt: PromptContentRequest,
    request: Request,
) -> Response:
    """Tworzy prompt i jego początkową wersję bez przypisywania do algorytmów."""
    try:
        prompt_id = request.app.state.repository.save_prompt_content(
            prompt_type, None, prompt.content
        )
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except mysql.connector.Error as error:
        raise HTTPException(
            status_code=503,
            detail="Nie udało się zapisać promptu w MySQL.",
        ) from error
    return Response(content=str(prompt_id), media_type="text/plain")


@app.put(
    "/api/prompts/{prompt_type}/{prompt_id}",
    response_class=Response,
)
def update_prompt(
    prompt_type: Literal["algorithm", "verification"],
    prompt_id: int,
    prompt: PromptContentRequest,
    request: Request,
) -> Response:
    """Zapisuje nową wersję treści bez nadpisywania historycznej wersji."""
    if prompt_id < 1:
        raise HTTPException(status_code=422, detail="Nieprawidłowe ID promptu.")
    try:
        saved_prompt_id = request.app.state.repository.save_prompt_content(
            prompt_type, prompt_id, prompt.content
        )
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except mysql.connector.Error as error:
        raise HTTPException(
            status_code=503,
            detail="Nie udało się zapisać nowej wersji promptu.",
        ) from error
    return Response(content=str(saved_prompt_id), media_type="text/plain")


@app.get("/api/reports/transactions/options", response_class=Response)
def transaction_report_options(request: Request) -> Response:
    """Udostępnia aktualne wartości do list wyboru raportu.

    :param request: Żądanie zawierające aktywne repozytorium bazy.
    :return: Opcje filtrów w TSV z wartościami zakodowanymi procentowo.
    :raises HTTPException: Z kodem 503, gdy MySQL nie udostępnia opcji.
    """
    try:
        dynamic_options = (
            request.app.state.repository.fetch_transaction_report_options()
        )
    except mysql.connector.Error as error:
        raise HTTPException(
            status_code=503,
            detail="Nie udało się pobrać opcji raportu transakcji z MySQL.",
        ) from error

    all_options = {
        column_name: list(
            TRANSACTION_REPORT_STATIC_OPTIONS.get(column_name, [])
        )
        for column_name in (
            *TRANSACTION_PAGE_COLUMNS,
            "signal_era",
        )
    }
    for column_name, values in dynamic_options.items():
        all_options[column_name] = [
            (value, label if label else "(pusta wartość)")
            for value, label in values
        ]
    all_options["verification_prompt_version"].append(
        (NO_PROMPT_VERSION_FILTER_VALUE, "Brak wersji")
    )
    all_options["ai_decision_reason_msg"].append(
        (LEGACY_REASON_FILTER_VALUE, "Stary reason")
    )

    report_lines = []
    for column_name, option_values in all_options.items():
        for value, label in option_values:
            report_lines.append(
                "\t".join(
                    (
                        quote(column_name, safe=""),
                        quote(value, safe=""),
                        quote(label, safe=""),
                    )
                )
            )
    return Response(
        content="\n".join(report_lines),
        media_type="text/tab-separated-values; charset=utf-8",
    )


@app.post("/api/reports/transactions/filtered", response_class=Response)
def filtered_transaction_report(
    request: Request,
    report: TransactionReportRequest,
    start_date: date,
    end_date: date,
    page: int = Query(ge=0, le=1000000),
    start_time: datetime_time | None = None,
    end_time: datetime_time | None = None,
) -> Response:
    """Zwraca stronę danych i podsumowanie dla wybranych kolumn.

    :param request: Żądanie zawierające aktywne repozytorium bazy.
    :param report: Kolumny i filtry przekazane w treści JSON.
    :param start_date: Początek włącznego zakresu dat sygnału.
    :param end_date: Koniec włącznego zakresu dat sygnału.
    :param page: Numer strony liczony od zera.
    :param start_time: Opcjonalna lokalna godzina początku każdego dnia.
    :param end_time: Opcjonalna lokalna godzina końca każdego dnia.
    :return: Maksymalnie 10 wierszy oraz wiersz podsumowania w formacie TSV.
    :raises HTTPException: Z kodem 422 dla błędnego wyboru lub 503 dla błędu MySQL.
    """
    if end_date < start_date:
        raise HTTPException(
            status_code=422,
            detail="Data końcowa nie może być wcześniejsza niż data początkowa.",
        )
    try:
        validate_time_range(start_time, end_time)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error

    if len(set(report.columns)) != len(report.columns):
        raise HTTPException(
            status_code=422,
            detail="Raport nie może zawierać powtórzonych kolumn.",
        )
    unknown_columns = set(report.columns) - set(TRANSACTION_PAGE_COLUMNS)
    if unknown_columns:
        raise HTTPException(
            status_code=422,
            detail="Raport zawiera nieobsługiwane kolumny.",
        )
    selected_weight = sum(
        TRANSACTION_PAGE_COLUMNS[column_name]["weight"]
        for column_name in report.columns
    )
    if selected_weight > 32:
        raise HTTPException(
            status_code=422,
            detail="Raport może zawierać najwyżej osiem jednostek szerokości.",
        )
    if (
        ("selected_candle_balance" in report.columns)
        != (report.candle_minute is not None)
    ):
        raise HTTPException(
            status_code=422,
            detail=(
                "Kolumna salda wybranej minuty wymaga numeru świecy od 1 do 60."
            ),
        )

    for column_name, selected_values in report.filters.items():
        if (
            column_name not in report.columns
            and column_name != "signal_era"
        ):
            raise HTTPException(
                status_code=422,
                detail="Filtry można ustawiać tylko dla wybranych kolumn.",
            )
        if len(selected_values) > 1000 or any(
            len(value) > 255 for value in selected_values
        ):
            raise HTTPException(
                status_code=422,
                detail="Filtr zawiera zbyt wiele lub zbyt długie wartości.",
            )
        allowed_options = TRANSACTION_REPORT_STATIC_OPTIONS.get(column_name)
        if allowed_options is not None:
            allowed_values = {value for value, _label in allowed_options}
            if column_name == "signal_era":
                allowed_values |= SIGNAL_ERA_HIDDEN_VALUES
            if any(value not in allowed_values for value in selected_values):
                raise HTTPException(
                    status_code=422,
                    detail="Filtr zawiera nieobsługiwaną wartość.",
                )

    try:
        time_parameters = (
            {"start_time": start_time, "end_time": end_time}
            if start_time is not None or end_time is not None
            else {}
        )
        rows, summary, has_next_page, page_count = (
            request.app.state.repository.fetch_transaction_report_page(
                start_date,
                end_date,
                page,
                report.columns,
                report.filters,
                report.candle_minute,
                include_pending_results=report.include_pending_results,
                variant=report.variant,
                **time_parameters,
            )
        )
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except mysql.connector.Error as error:
        raise HTTPException(
            status_code=503,
            detail="Nie udało się wygenerować raportu transakcji z MySQL.",
        ) from error

    report_lines = [
        "1" if has_next_page else "0",
        str(page_count),
        str(len(rows)),
    ]
    report_lines.extend(
        "\t".join(quote(value, safe="") for value in row)
        for row in rows
    )
    report_lines.append(
        "\t".join(quote(value, safe="") for value in summary)
    )
    return Response(
        content="\n".join(report_lines),
        media_type="text/tab-separated-values; charset=utf-8",
    )


@app.get("/api/reports/transactions/export/catalog", response_class=Response)
def transaction_export_catalog() -> Response:
    """Udostępnia listę wymiarów grupowania i analizowanych wartości.

    :return: TSV z wierszami "dimension|metric", kluczem, etykietą i kolorem.
    """
    lines = [
        "\t".join(("dimension", key, quote(item.label, safe=""), ""))
        for key, item in GROUPING_DIMENSIONS.items()
    ]
    lines.extend(
        "\t".join(("metric", key, quote(item.label, safe=""), item.color))
        for key, item in ANALYZED_METRICS.items()
    )
    return Response(
        content="\n".join(lines),
        media_type="text/tab-separated-values; charset=utf-8",
    )


@app.post("/api/reports/transactions/export/count", response_class=Response)
def transaction_export_count(
    request: Request,
    export: TransactionExportRequest,
    start_date: date,
    end_date: date,
) -> Response:
    """Zlicza rekordy, które trafią do raportu, według filtrów tabeli.

    :param request: Żądanie z aktywnym repozytorium bazy.
    :param export: Filtry i ustawienia raportu.
    :param start_date: Początek włącznego zakresu dat sygnału.
    :param end_date: Koniec włącznego zakresu dat sygnału.
    :return: Tekst "liczba_transakcji<TAB>liczba_sygnałów".
    :raises HTTPException: Z kodem 422 dla błędnej konfiguracji lub 503 dla błędu MySQL.
    """
    service = _prepare_transaction_export(request, export, start_date, end_date)
    transaction_count, signal_count = _run_transaction_export(
        lambda: service.count_records(start_date, end_date, export.filters)
    )
    return Response(
        content=f"{transaction_count}\t{signal_count}",
        media_type="text/plain; charset=utf-8",
    )


@app.post("/api/reports/transactions/export/pdf", response_class=Response)
def transaction_export_pdf(
    request: Request,
    export: TransactionExportRequest,
    start_date: date,
    end_date: date,
) -> Response:
    """Generuje raport PDF ze statystykami grup transakcji.

    :param request: Żądanie z aktywnym repozytorium bazy.
    :param export: Filtry, grupowanie i analizowane wartości.
    :param start_date: Początek włącznego zakresu dat sygnału.
    :param end_date: Koniec włącznego zakresu dat sygnału.
    :return: Plik PDF.
    :raises HTTPException: Z kodem 422 dla błędnej konfiguracji lub 503 dla błędu bazy.
    """
    service = _prepare_transaction_export(request, export, start_date, end_date)
    content = _run_transaction_export(
        lambda: service.build_pdf(
            start_date, end_date, export.filters,
            export.group_by, export.metrics, export.variants,
        )
    )
    return Response(content=content, media_type="application/pdf")


@app.post("/api/reports/transactions/export/llm", response_class=Response)
def transaction_export_llm(
    request: Request,
    export: TransactionExportRequest,
    start_date: date,
    end_date: date,
) -> Response:
    """Generuje paczkę ZIP z danymi do analizy przez model LLM.

    :param request: Żądanie z aktywnym repozytorium bazy.
    :param export: Filtry, grupowanie i analizowane wartości.
    :param start_date: Początek włącznego zakresu dat sygnału.
    :param end_date: Koniec włącznego zakresu dat sygnału.
    :return: Plik ZIP (README, transactions, summary, columns).
    :raises HTTPException: Z kodem 422 dla błędnej konfiguracji lub 503 dla błędu bazy.
    """
    service = _prepare_transaction_export(request, export, start_date, end_date)
    content = _run_transaction_export(
        lambda: service.build_llm_archive(
            start_date, end_date, export.filters,
            export.group_by, export.metrics, export.include_reasons,
        )
    )
    return Response(content=content, media_type="application/zip")


@app.get("/api/candles/gaps", response_class=Response)
def candle_gap_report(
    request: Request,
    page: int = Query(ge=0, le=1000000),
) -> Response:
    """Zwraca stronę 20 luk świecowych wraz ze statusem i czasami UTC."""
    try:
        rows, has_next_page = (
            request.app.state.repository.fetch_candle_gap_page(page)
        )
    except mysql.connector.Error as error:
        raise HTTPException(
            status_code=503,
            detail="Nie udało się odczytać tabeli brakujących świec.",
        ) from error

    report_lines = ["1" if has_next_page else "0"]
    report_lines.extend(
        "\t".join((symbol, candle_time, status, detected_at, filled_at or "--"))
        for symbol, candle_time, status, detected_at, filled_at in rows
    )
    return Response(
        content="\n".join(report_lines),
        media_type="text/tab-separated-values; charset=utf-8",
    )


# Backend: odrębny kursor każdego klienta nie usuwa ani nie przejmuje powiadomień.
@app.get("/api/signals/grok-sp500/notifications/cursor")
def grok_sp500_notification_cursor(request: Request) -> dict[str, int]:
    """Zwraca aktualny kursor startowy; 503 oznacza błąd odczytu bazy."""
    try:
        return {"cursor": request.app.state.repository.grok_sp500_notification_cursor()}
    except mysql.connector.Error as error:
        raise HTTPException(status_code=503, detail="Nie można odczytać kursora powiadomień Groka.") from error


@app.get("/api/signals/grok-sp500/notifications")
def grok_sp500_notifications(
    request: Request,
    after_id: int = Query(ge=0, le=18446744073709551615),
    limit: int = Query(default=100, ge=1, le=100),
) -> dict:
    """Zwraca stronę ID Groka ES po after_id; 422 oznacza błędne argumenty, 503 błąd bazy."""
    try:
        ids, has_more = request.app.state.repository.grok_sp500_notification_ids(after_id, limit)
    except mysql.connector.Error as error:
        raise HTTPException(status_code=503, detail="Nie można odczytać powiadomień Groka.") from error
    return {"ids": ids, "next_cursor": ids[-1] if ids else after_id, "has_more": has_more}


@app.get("/api/signals/usdmxn/notifications")
def usdmxn_notifications(
    request: Request,
    limit: int = Query(default=100, ge=1, le=100),
) -> dict[str, list[int]]:
    """Zwraca oczekujące powiadomienia USD/MXN.

    Args:
        request: Żądanie API z repozytorium bazy danych.
        limit: Maksymalna liczba identyfikatorów w odpowiedzi.

    Returns:
        Identyfikatory oczekujące na odtworzenie przez klienta C++.

    Raises:
        HTTPException: Z kodem 503, gdy odczyt bazy się nie powiedzie.
    """
    try:
        notification_ids = (
            request.app.state.repository.fetch_usdmxn_notification_ids(limit)
        )
    except mysql.connector.Error as error:
        raise HTTPException(
            status_code=503,
            detail="Nie można odczytać powiadomień USD/MXN.",
        ) from error
    return {"ids": notification_ids}


@app.post("/api/signals/usdmxn/notifications/{notification_id}/ack")
def acknowledge_usdmxn_notification(
    notification_id: int,
    request: Request,
) -> dict[str, bool]:
    """Potwierdza odtworzenie dźwięku dla jednego powiadomienia USD/MXN.

    Args:
        notification_id: Identyfikator odebranego zdarzenia outboxa.
        request: Żądanie API z repozytorium bazy danych.

    Returns:
        Potwierdzenie, że zdarzenie istnieje i zostało obsłużone.

    Raises:
        HTTPException: Z kodem 422, 404 lub 503 przy błędnych danych,
            brakującym zdarzeniu albo błędzie bazy.
    """
    if notification_id < 1:
        raise HTTPException(
            status_code=422,
            detail="Identyfikator powiadomienia musi być dodatni.",
        )
    try:
        acknowledged = (
            request.app.state.repository.acknowledge_usdmxn_notification(
                notification_id
            )
        )
    except mysql.connector.Error as error:
        raise HTTPException(
            status_code=503,
            detail="Nie można potwierdzić powiadomienia USD/MXN.",
        ) from error
    if not acknowledged:
        raise HTTPException(
            status_code=404,
            detail="Powiadomienie USD/MXN nie istnieje.",
        )
    return {"acknowledged": True}


@app.get("/api/signals/usdjpy/notifications")
def usdjpy_notifications(
    request: Request,
    limit: int = Query(default=100, ge=1, le=100),
) -> dict[str, list[int]]:
    """Zwraca oczekujące powiadomienia USD/JPY dla klienta C++."""
    try:
        notification_ids = (
            request.app.state.repository.fetch_usdjpy_notification_ids(limit)
        )
    except mysql.connector.Error as error:
        raise HTTPException(
            status_code=503,
            detail="Nie można odczytać powiadomień USD/JPY.",
        ) from error
    return {"ids": notification_ids}


@app.post("/api/signals/usdjpy/notifications/{notification_id}/ack")
def acknowledge_usdjpy_notification(
    notification_id: int,
    request: Request,
) -> dict[str, bool]:
    """Potwierdza odtworzenie dźwięku dla jednego powiadomienia USD/JPY."""
    if notification_id < 1:
        raise HTTPException(
            status_code=422,
            detail="Identyfikator powiadomienia musi być dodatni.",
        )
    try:
        acknowledged = (
            request.app.state.repository.acknowledge_usdjpy_notification(
                notification_id
            )
        )
    except mysql.connector.Error as error:
        raise HTTPException(
            status_code=503,
            detail="Nie można potwierdzić powiadomienia USD/JPY.",
        ) from error
    if not acknowledged:
        raise HTTPException(
            status_code=404,
            detail="Powiadomienie USD/JPY nie istnieje.",
        )
    return {"acknowledged": True}


@app.get("/api/signals/report", response_class=Response)
def signal_report(
    request: Request,
    page: int = Query(ge=0, le=1000000),
    start_date: date | None = None,
    end_date: date | None = None,
    product: list[str] = Query(default=[]),
    algorithm: list[str] = Query(default=[]),
    ai_decision: list[str] = Query(default=[]),
    deal_20_sign: list[str] = Query(default=[]),
    signal_direction: list[str] = Query(default=[]),
    average_saldo_20_sign: list[str] = Query(default=[]),
    max_profit_20_sign: list[str] = Query(default=[]),
    signal_id: list[str] = Query(default=[]),
) -> Response:
    """Zwraca filtrowane sygnały wraz z decyzjami AI jako dane TSV."""
    try:
        (
            rows,
            has_next_page,
            page_count,
            average_saldo_summary,
            max_profit_summary,
        ) = (
            request.app.state.repository.fetch_signal_page(
                page,
                start_date,
                end_date,
                {
                    "product": product,
                    "algorithm": algorithm,
                    "ai_decision": ai_decision,
                    "deal_20_sign": deal_20_sign,
                    "signal_direction": signal_direction,
                    "average_saldo_20_sign": average_saldo_20_sign,
                    "max_profit_20_sign": max_profit_20_sign,
                    "signal_id": signal_id,
                },
            )
        )
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except mysql.connector.Error as error:
        raise HTTPException(
            status_code=503,
            detail="Nie udało się odczytać tabeli sygnałów.",
        ) from error

    report_lines = [
        "1" if has_next_page else "0",
        str(page_count),
        average_saldo_summary,
        max_profit_summary,
    ]
    report_lines.extend("\t".join(row) for row in rows)
    return Response(
        content="\n".join(report_lines),
        media_type="text/tab-separated-values; charset=utf-8",
    )


@app.get("/api/signals/report/options", response_class=Response)
def signal_report_options(request: Request) -> Response:
    """Zwraca opcje produktów, algorytmów i decyzji weryfikatorów w TSV."""
    try:
        options = request.app.state.repository.fetch_signal_report_options()
    except mysql.connector.Error as error:
        raise HTTPException(
            status_code=503,
            detail="Nie udało się odczytać opcji filtrów sygnałów.",
        ) from error

    option_lines = [
        "\t".join(
            (field, quote(value, safe=""), quote(label, safe=""))
        )
        for field in ("product", "algorithm", "ai_decision")
        for value, label in options[field]
    ]
    return Response(
        content="\n".join(option_lines),
        media_type="text/tab-separated-values; charset=utf-8",
    )


@app.get("/api/signals/potential", response_class=Response)
def signal_potential_details(
    request: Request,
    signal_id: int = Query(ge=1),
) -> Response:
    """Zwraca końcowe wyniki pojedynczego sygnału w formacie TSV."""
    try:
        details = request.app.state.repository.fetch_signal_potential(signal_id)
    except mysql.connector.Error as error:
        raise HTTPException(
            status_code=503,
            detail="Nie udało się odczytać wyników sygnału.",
        ) from error
    if details is None:
        raise HTTPException(
            status_code=404,
            detail="Nie znaleziono wyników dla wskazanego sygnału.",
        )
    return Response(
        content="\t".join(details),
        media_type="text/tab-separated-values; charset=utf-8",
    )


@app.get("/api/signals/ai-verifications", response_class=Response)
def signal_ai_verifications(
    request: Request,
    signal_id: int = Query(ge=1),
) -> Response:
    """Zwraca zapisane decyzje weryfikatorów jako bezpieczne wiersze TSV."""
    try:
        verifications = (
            request.app.state.repository.fetch_signal_ai_verifications(
                signal_id
            )
        )
    except mysql.connector.Error as error:
        raise HTTPException(
            status_code=503,
            detail="Nie udało się odczytać weryfikacji AI sygnału.",
        ) from error

    verification_lines = [
        "\t".join(quote(value, safe="") for value in verification)
        for verification in verifications
    ]
    return Response(
        content="\n".join(verification_lines),
        media_type="text/tab-separated-values; charset=utf-8",
    )


# Backend
@app.get("/api/transactions/{transaction_id}/details", response_class=Response)
def transaction_details(request: Request, transaction_id: int) -> Response:
    """Zwraca komplet danych jednej transakcji w formacie TSV.

    Args:
        request: Żądanie z dostępem do repozytorium bazy.
        transaction_id: Identyfikator z tabeli ``transactions`` (dodatni).

    Raises:
        HTTPException: 422 dla niedodatniego ID, 404 dla nieistniejącej
            transakcji, 503 gdy baza jest niedostępna.
    """
    if transaction_id < 1:
        raise HTTPException(
            status_code=422,
            detail="Identyfikator transakcji musi być dodatni.",
        )
    details_repository = TransactionDetailsRepository(
        request.app.state.repository.database_settings
    )
    try:
        data = details_repository.fetch(transaction_id)
    except mysql.connector.Error as error:
        raise HTTPException(
            status_code=503,
            detail="Nie udało się odczytać szczegółów transakcji.",
        ) from error
    if data is None:
        raise HTTPException(
            status_code=404, detail="Nie znaleziono wskazanej transakcji."
        )
    return Response(
        content=serialize_transaction_details(data),
        media_type="text/tab-separated-values; charset=utf-8",
    )


# Backend
@app.get("/api/signals/transactions", response_class=Response)
def signal_transactions(
    request: Request,
    signal_id: int = Query(ge=1),
) -> Response:
    """Zwraca transakcje powiązane z sygnałem (id, weryfikator, tryb, kierunek, status)."""
    details_repository = TransactionDetailsRepository(
        request.app.state.repository.database_settings
    )
    try:
        transactions = details_repository.fetch_signal_transactions(signal_id)
    except mysql.connector.Error as error:
        raise HTTPException(
            status_code=503,
            detail="Nie udało się odczytać transakcji sygnału.",
        ) from error
    lines = [
        encode_line(
            (
                row["transaction_id"], row["verifier_id"], row["mode"],
                row["ai_decision_status"], row["transaction_status"],
            )
        )
        for row in transactions
    ]
    return Response(
        content="\n".join(lines),
        media_type="text/tab-separated-values; charset=utf-8",
    )


app.state.repository = repository
app.state.eurusd_strategy = eurusd_strategy
app.state.dax40_strategy = dax40_strategy
app.state.dax40_storage = dax40_storage
app.state.dax40_last_processed_timestamp = None
app.state.chat_dax40_strategy = chat_dax40_strategy
app.state.chat_dax40_storage = chat_dax40_storage
app.state.chat_dax40_last_processed_timestamp = None
app.state.usdmxn_strategy = usdmxn_strategy
app.state.usdmxn_storage = usdmxn_storage
app.state.usdmxn_last_processed_timestamp = None
app.state.grok45_usdmxn_strategy = grok45_usdmxn_strategy
app.state.grok45_usdmxn_storage = grok45_usdmxn_storage
app.state.grok45_usdmxn_last_processed_timestamp = None
app.state.grok45_btcusd_strategy = btcusd_strategy
app.state.grok45_btcusd_storage = btcusd_storage
app.state.grok45_btcusd_last_processed_timestamp = None
app.state.chat_gpt6_btcusd_strategy = chat_gpt6_btcusd_strategy
app.state.chat_gpt6_btcusd_storage = chat_gpt6_btcusd_storage
app.state.chat_gpt6_btcusd_last_processed_timestamp = None
app.state.claude_btcusd_strategy = claude_btcusd_strategy
app.state.claude_btcusd_storage = claude_btcusd_storage
app.state.claude_btcusd_last_processed_timestamp = None
app.state.strategy_ready = False
app.state.grok45_v2_candles = []
