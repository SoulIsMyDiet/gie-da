"""Zamiana danych szczegółów transakcji na odpowiedź TSV dla klienta C++.

Format: każda linia to pola rozdzielone tabulatorem, zakodowane procentowo
(``urllib.parse.quote``). Pierwsze pole to typ linii:

* ``KV``  - pojedyncza wartość: ``KV <klucz> <wartość>``;
* ``SIB`` - transakcja tego samego sygnału;
* ``AI``  - jedna decyzja AI;
* ``VAR`` - jeden wariant TP/SL (z oryginałem na początku);
* ``ATT`` - jedna próba weryfikacji AI;
* ``CND`` - jedna świeca M1.

Brak danych w bazie jest zawsze pustym polem - nigdy zerem ani wartością
zastępczą. Wartości wyliczone (odległości, potencjalny zysk/strata, powód
zakończenia oryginału) mają osobne klucze, aby klient mógł je opisać jako
wyliczone, a nie zapisane.
"""

# Backend
from __future__ import annotations

import calendar
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Iterable
from urllib.parse import quote
from zoneinfo import ZoneInfo

from signal_candle_source import CandleSource
from transaction_details_repository import TransactionDetailsData
from transaction_pip_distance import calculate_price_distances
from transaction_simulation_rules import (
    calculate_balance,
    calculate_deal_value,
    decide_exit,
)
from transaction_variant_definitions import (
    ALTERNATIVE_VARIANT_KEYS,
    ORIGINAL_VARIANT,
    VARIANT_LABELS,
)

WARSAW_TIME_ZONE = ZoneInfo("Europe/Warsaw")


def format_value(value: Any) -> str:
    """Zamienia wartość z bazy na tekst; NULL daje pusty tekst.

    Liczby dziesiętne tracą zbędne zera końcowe, a daty nie są tu obsługiwane
    (służą do tego ``utc_epoch`` i ``warsaw_text``).

    Args:
        value: Wartość odczytana z MySQL albo None.

    Returns:
        Tekst gotowy do zakodowania procentowego.
    """
    if value is None:
        return ""
    if isinstance(value, Decimal):
        text = format(value, "f")
        return text.rstrip("0").rstrip(".") if "." in text else text
    if isinstance(value, bool):
        return "1" if value else "0"
    return str(value)


def utc_epoch(value: datetime | None) -> str:
    """Zwraca epokę UTC w sekundach dla naiwnego czasu UTC albo pusty tekst."""
    if value is None:
        return ""
    return str(calendar.timegm(value.utctimetuple()))


def warsaw_text(value: datetime | None) -> str:
    """Zwraca czas UTC jako ``YYYY-MM-DD HH:MM:SS`` w strefie Europe/Warsaw."""
    if value is None:
        return ""
    local = value.replace(tzinfo=timezone.utc).astimezone(WARSAW_TIME_ZONE)
    return local.strftime("%Y-%m-%d %H:%M:%S")


def signal_datetime_text(value: Any) -> str:
    """Formatuje czas sygnału zapisany lokalnie (Warszawa) tak jak lista sygnałów."""
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    return format_value(value)


def encode_line(fields: Iterable[Any]) -> str:
    """Koduje pola linii procentowo i łączy je tabulatorami."""
    return "\t".join(quote(format_value(field), safe="") for field in fields)


def derive_original_exit_reason(data: TransactionDetailsData) -> str | None:
    """Ustala powód zakończenia zamkniętej transakcji z zapisanych świec.

    Tabela ``transactions`` nie przechowuje powodu zakończenia, więc jest on
    wyliczany tą samą regułą, której używa tracker (``decide_exit``): świeca
    wyjścia to ta, która rozpoczęła się minutę przed ``closed_at_utc``.

    Args:
        data: Dane transakcji ze świecami z okna wokół zamknięcia.

    Returns:
        ``take_profit``, ``stop_loss`` albo None, gdy transakcja nie jest
        zamknięta lub brakuje świecy wyjścia (nie zgadujemy).
    """
    transaction = data.transaction
    closed_at = transaction.get("closed_at_utc")
    if transaction.get("transaction_status") != "closed" or closed_at is None:
        return None
    exit_candle_open = closed_at - timedelta(minutes=1)
    for candle in data.candles:
        if candle["candle_open_utc"] == exit_candle_open:
            decision = decide_exit(
                transaction["ai_decision_status"],
                Decimal(str(candle["high"])),
                Decimal(str(candle["low"])),
                Decimal(str(transaction["stop_loss_price"])),
                Decimal(str(transaction["take_profit_price"])),
            )
            return decision.reason
    return None


def _potential_profit_and_loss(
    transaction: dict[str, Any],
) -> dict[str, Decimal]:
    """Wylicza wynik przy trafieniu TP i SL tymi samymi wzorami co symulacja.

    Używa ``calculate_balance`` i ``calculate_deal_value`` bez zmian, więc
    wartości są spójne z zapisanymi wynikami transakcji.
    """
    direction = transaction["ai_decision_status"]
    entry = Decimal(str(transaction["open_price"]))
    spread = Decimal(str(transaction["true_spread"]))
    result: dict[str, Decimal] = {}
    for key, price_name in (("profit", "take_profit_price"), ("loss", "stop_loss_price")):
        saldo = calculate_balance(
            direction, entry, Decimal(str(transaction[price_name])), spread
        )
        result[f"potential_{key}"] = saldo
        result[f"potential_{key}_100zl"] = calculate_deal_value(saldo, entry)
    return result


def build_scalar_pairs(data: TransactionDetailsData) -> list[tuple[str, Any]]:
    """Buduje listę par klucz-wartość z danych transakcji, sygnału i potencjału.

    Args:
        data: Dane z repozytorium.

    Returns:
        Lista par w stałej kolejności; wartość None oznacza brak danych.
    """
    t = data.transaction
    exit_reason = derive_original_exit_reason(data)
    close_price = None
    if exit_reason == "take_profit":
        close_price = t["take_profit_price"]
    elif exit_reason == "stop_loss":
        close_price = t["stop_loss_price"]

    pairs: list[tuple[str, Any]] = [
        ("transaction_id", t["transaction_id"]),
        ("signal_id", t["signal_id"]),
        ("product", t["product"]),
        ("direction", t["ai_decision_status"]),
        ("signal_direction", t["signal_status"]),
        ("signal_column_direction", t["signal_direction"]),
        ("algorithm_name", t["algorithm_name"]),
        ("verifier_id", t["verifier_id"]),
        ("mode", t["mode"]),
        ("status", t["transaction_status"]),
        ("signal_datetime", signal_datetime_text(t["signal_datetime"])),
        ("signal_close_epoch", utc_epoch(t["signal_close_utc"])),
        ("signal_close_text", warsaw_text(t["signal_close_utc"])),
        ("calculation_start_epoch", utc_epoch(t["calculation_start_utc"])),
        ("opened_epoch", utc_epoch(t["opened_at_utc"])),
        ("opened_text", warsaw_text(t["opened_at_utc"])),
        ("closed_epoch", utc_epoch(t["closed_at_utc"])),
        ("closed_text", warsaw_text(t["closed_at_utc"])),
        ("open_price", t["open_price"]),
        ("take_profit", t["take_profit_price"]),
        ("stop_loss", t["stop_loss_price"]),
        ("true_spread", t["true_spread"]),
        ("saldo", t["transaction_saldo"]),
        ("deal_100zl", t["transaction_100zl_deal"]),
        ("time_to_open_candles", t["time_to_open"]),
        ("time_to_close_candles", t["time_from_open_to_close"]),
        ("derived_exit_reason", exit_reason),
        ("derived_close_price", close_price),
        ("signal_price", t["signal_price"]),
        ("signal_parameters", t["signal_parameters"]),
        ("signal_ai_decision", t["signal_ai_decision"]),
        ("signal_candles_count", t["candles_count"]),
        ("signal_source_timestamp", t["source_timestamp"]),
        ("signal_legacy_transaction_id", t["signal_legacy_transaction_id"]),
        ("algorithm_prompt", t.get("algorithm_prompt")),
    ]

    distances = calculate_price_distances(
        t["product"], t["open_price"], t["take_profit_price"], t["stop_loss_price"]
    )
    if distances is not None:
        pairs += [
            ("distance_unit", distances.unit_label),
            ("distance_tp", distances.take_profit),
            ("distance_sl", distances.stop_loss),
            ("distance_tp_sl", distances.take_profit_to_stop_loss),
        ]
    if t["ai_decision_status"] in ("long", "short"):
        pairs += list(_potential_profit_and_loss(t).items())

    if t.get("potential_signal_id") is not None:
        pairs += [
            ("pot_calculated", t["potential_calculated"]),
            ("pot_saldo_20", t["potential_saldo_20"]),
            ("pot_average_20", t["potential_average_20"]),
            ("pot_best_candle_20", t["potential_best_candle_20"]),
            ("pot_deal_20", t["potential_deal_20"]),
            ("pot_saldo_60", t["potential_saldo_60"]),
            ("pot_average_60", t["potential_average_60"]),
            ("pot_best_candle_60", t["potential_best_candle_60"]),
            ("pot_deal_60", t["potential_deal_60"]),
            ("pot_average_spread", t["potential_average_spread"]),
        ]

    job = data.verification_job
    if job is not None:
        pairs += [
            ("job_status", job["status"]),
            ("job_last_error", job["last_error"]),
            ("job_last_error_type", job["last_error_type"]),
            ("job_provider", job["assigned_provider_id"]),
        ]

    window = data.candle_window
    pairs += [
        ("candle_source", CandleSource.from_value(t.get("candle_source")).table),
        ("candle_count", len(data.candles)),
        ("candle_window_start_epoch", utc_epoch(window[0]) if window else ""),
        ("candle_window_end_epoch", utc_epoch(window[1]) if window else ""),
    ]
    return pairs


def _prompt_version_text(row: dict[str, Any]) -> str:
    """Składa numer wersji promptu ``major.minor`` albo zwraca pusty tekst."""
    if row["major_version"] is None or row["minor_version"] is None:
        return ""
    return f"{row['major_version']}.{row['minor_version']}"


def build_ai_lines(data: TransactionDetailsData) -> list[str]:
    """Buduje linie ``AI`` ze wszystkimi decyzjami sygnału.

    Pole ``used`` ma wartość 1 dla najnowszej wersji decyzji przypisanej do
    otwartej transakcji - to jednoznacznie ustalona decyzja, która utworzyła
    tę transakcję (relacja ``ai_decisions.transaction_id``).
    """
    latest_version: dict[int, int] = {}
    for row in data.ai_decisions:
        key = row["transaction_id"]
        latest_version[key] = max(latest_version.get(key, 0), row["version"])
    current_id = data.transaction["transaction_id"]
    lines = []
    for row in data.ai_decisions:
        is_used = (
            row["transaction_id"] == current_id
            and row["version"] == latest_version[current_id]
        )
        lines.append(
            encode_line(
                (
                    "AI",
                    row["decision_id"], row["transaction_id"], row["version"],
                    row["provider_id"], row["model_id"], row["ai_name"],
                    row["ai_decision"], row["ai_pts"], row["mode"],
                    utc_epoch(row["verified_at_utc"]),
                    warsaw_text(row["verified_at_utc"]),
                    _prompt_version_text(row),
                    row["ai_decision_reason_msg"],
                    row["ai_after_tramsaction_msg"], row["ai_response"],
                    row["open_price"], row["take_profit_price"],
                    row["stop_loss_price"], row["ai_decision_status"],
                    row["transaction_status"], 1 if is_used else 0,
                )
            )
        )
    return lines


def build_variant_lines(data: TransactionDetailsData) -> list[str]:
    """Buduje linie ``VAR``: oryginał z ``transactions`` i zapisane warianty.

    Oryginał nie ma w bazie powodu zakończenia, więc podajemy powód wyliczony
    ze świec (albo pusty). Alternatywne warianty pochodzą wyłącznie z
    ``transaction_variants`` - nie są liczone ponownie.
    """
    t = data.transaction
    lines = [
        encode_line(
            (
                "VAR", ORIGINAL_VARIANT, VARIANT_LABELS[ORIGINAL_VARIANT],
                "", "", t["take_profit_price"], t["stop_loss_price"],
                t["transaction_status"], "",
                derive_original_exit_reason(data), "",
                t["time_from_open_to_close"], t["transaction_saldo"],
                t["transaction_100zl_deal"], utc_epoch(t["closed_at_utc"]),
                warsaw_text(t["closed_at_utc"]), "", "",
            )
        )
    ]
    stored = {row["variant_type"]: row for row in data.variants}
    for key in ALTERNATIVE_VARIANT_KEYS:
        row = stored.get(key)
        if row is None:
            continue
        lines.append(
            encode_line(
                (
                    "VAR", key, VARIANT_LABELS[key],
                    row["tp_change_percent"], row["sl_change_percent"],
                    row["take_profit_price"], row["stop_loss_price"],
                    row["simulation_status"], row["status_reason"],
                    row["exit_reason"], row["same_candle_conflict"],
                    row["time_from_open_to_close"], row["transaction_saldo"],
                    row["transaction_100zl_deal"],
                    utc_epoch(row["closed_at_utc"]),
                    warsaw_text(row["closed_at_utc"]),
                    row["rules_version"],
                    warsaw_text(row["calculated_at_utc"]),
                )
            )
        )
    return lines


def serialize_transaction_details(data: TransactionDetailsData) -> str:
    """Składa pełną odpowiedź TSV szczegółów transakcji.

    Args:
        data: Dane z ``TransactionDetailsRepository.fetch``.

    Returns:
        Tekst odpowiedzi (linie rozdzielone ``\\n``, bez końcowego znaku nowej linii).
    """
    lines = [encode_line(("KV", key, value)) for key, value in build_scalar_pairs(data)]
    current_id = data.transaction["transaction_id"]
    for sibling in data.sibling_transactions:
        lines.append(
            encode_line(
                (
                    "SIB", sibling["transaction_id"], sibling["verifier_id"],
                    sibling["mode"], sibling["ai_decision_status"],
                    sibling["transaction_status"],
                    1 if sibling["transaction_id"] == current_id else 0,
                )
            )
        )
    lines += build_ai_lines(data)
    lines += build_variant_lines(data)
    for attempt in data.verification_attempts:
        lines.append(
            encode_line(
                (
                    "ATT", attempt["attempt_number"], attempt["provider_id"],
                    attempt["model_id"], attempt["status"],
                    attempt["error_type"], attempt["error_message"],
                    warsaw_text(attempt["started_at_utc"]),
                    warsaw_text(attempt["completed_at_utc"]),
                    attempt["verification_status"], attempt["http_status"],
                )
            )
        )
    for candle in data.candles:
        lines.append(
            encode_line(
                (
                    "CND", utc_epoch(candle["candle_open_utc"]),
                    candle["open"], candle["high"], candle["low"],
                    candle["close"], candle["bid"], candle["ask"],
                )
            )
        )
    return "\n".join(lines)
