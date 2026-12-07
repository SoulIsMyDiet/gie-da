"""Jednorazowa analiza i pętla oczekująca na zamknięte świece USD/JPY."""

import argparse
from datetime import datetime, timedelta, timezone
import json
import logging
import sys
from pathlib import Path
from threading import Event
from typing import Any, Callable

import mysql.connector

import config
from schedule import UTC, expected_candle_opens, is_trading_minute
from signal_logic import generate_signal
from sound import play_signal_beep
from storage import (
    USDJPYStorage,
    default_state_path,
    read_loop_state,
    write_loop_state,
)

logger = logging.getLogger(__name__)


def analyze_candle(
    storage: USDJPYStorage,
    opened: datetime,
    now: datetime | None = None,
    context_candles: list[dict[str, Any]] | None = None,
) -> tuple[dict, bool]:
    """Analizuje i zapisuje jedną zamkniętą świecę, chroniąc przed duplikatem.

    Args:
        storage: Odczytuje historię i zapisuje wynik w MySQL.
        opened: Czas otwarcia ocenianej świecy.
        now: Opcjonalny czas odniesienia; domyślnie aktualny czas UTC.
        context_candles: Opcjonalna, już pobrana historia kończąca się na tej świecy.

    Raises:
        ValueError: Gdy czas jest nieprawidłowy, świeca otwarta lub brak jej w bazie.
        mysql.connector.Error: Gdy operacja bazy danych zawiedzie.
    """
    if opened.tzinfo is None or opened.utcoffset() is None:
        raise ValueError("Czas otwarcia świecy musi zawierać strefę.")
    opened = opened.astimezone(UTC)
    now = datetime.now(UTC) if now is None else now
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("Czas bieżący musi zawierać strefę.")
    now = now.astimezone(UTC)
    if opened.second or opened.microsecond:
        raise ValueError("Otwarcie świecy M1 musi przypadać na pełną minutę.")
    closed = opened + timedelta(seconds=config.CANDLE_DURATION_SECONDS)
    if closed > now:
        raise ValueError("Nie można analizować formowanej świecy.")
    closed_epoch = int(closed.timestamp())
    previous = storage.get_processed_signal(closed_epoch)
    if previous is not None:
        return previous, False
    candles = (
        storage.load_context(opened)
        if context_candles is None
        else context_candles
    )
    if not candles or candles[-1]["timestamp_utc"].astimezone(UTC) != opened:
        raise ValueError("Nie znaleziono wskazanej świecy w historii.")
    signal_history = storage.signal_history(closed)
    result = generate_signal(candles, now=now, signal_history=signal_history)
    result_opened = datetime.fromisoformat(result["candle_open_time"]).astimezone(UTC)
    if result_opened != opened or result["timestamp"] != closed_epoch:
        raise ValueError("Wynik strategii nie dotyczy wskazanej świecy.")
    return result, storage.save_signal(result, len(candles))


def _analyze_api_batch(
    storage: USDJPYStorage,
    candle_open_epochs: list[int],
    now: datetime,
) -> list[dict[str, object]]:
    """Analizuje paczkę z jednym odczytem historii, izolując błędy minut.

    Args:
        storage: Odczytuje historię i zapisuje wyniki w MySQL.
        candle_open_epochs: Epoki UTC otwarć świec przeznaczonych do oceny.
        now: Wspólny czas odniesienia dla wszystkich świec z paczki.

    Returns:
        Wynik LONG/SHORT/NONE albo znacznik błędu dla każdej epoki wejściowej.
    """
    if not candle_open_epochs:
        return []

    ordered_epochs = sorted(candle_open_epochs)
    latest_open = datetime.fromtimestamp(ordered_epochs[-1], UTC)
    history_limit = config.HISTORY_LIMIT + len(ordered_epochs)
    try:
        complete_history = storage.load_context(
            latest_open, limit=history_limit
        )
    except (mysql.connector.Error, ValueError):
        logger.exception(
            "Nie udało się pobrać historii dla paczki USD/JPY."
        )
        return [
            {"candle_open_epoch": epoch, "error": True}
            for epoch in ordered_epochs
        ]

    results = []
    available_candles = []
    next_candle_index = 0
    for candle_open_epoch in ordered_epochs:
        opened = datetime.fromtimestamp(candle_open_epoch, UTC)
        while (
            next_candle_index < len(complete_history)
            and complete_history[next_candle_index]["timestamp_utc"].astimezone(UTC)
            <= opened
        ):
            available_candles.append(complete_history[next_candle_index])
            next_candle_index += 1
        context_candles = available_candles[-config.HISTORY_LIMIT:]
        try:
            result, saved = analyze_candle(
                storage,
                opened,
                now,
                context_candles=context_candles,
            )
            results.append(
                {
                    "candle_open_epoch": candle_open_epoch,
                    "signal": result["signal"],
                    "saved": saved,
                }
            )
        except (mysql.connector.Error, ValueError):
            logger.exception(
                "Nie udało się przeanalizować świecy USD/JPY %s z paczki.",
                opened.isoformat(),
            )
            results.append(
                {"candle_open_epoch": candle_open_epoch, "error": True}
            )
    return results


def _initial_cursor(storage: USDJPYStorage, state_path: Path) -> int | None:
    """Wznawia pracę z najpóźniejszego wiarygodnego stanu lokalnego lub bazy."""
    state_cursor = read_loop_state(state_path)
    processed_close = storage.latest_processed_close_epoch()
    database_cursor = processed_close - config.CANDLE_DURATION_SECONDS if processed_close else None
    candidates = [value for value in (state_cursor, database_cursor) if value is not None]
    if candidates:
        cursor = max(candidates)
    else:
        latest_open = storage.latest_candle_open_epoch()
        cursor = (
            latest_open - config.CANDLE_DURATION_SECONDS
            if latest_open is not None
            else None
        )
    if cursor is not None:
        write_loop_state(state_path, cursor)
    return cursor


def run_loop(
    storage: USDJPYStorage | None = None,
    stop_event: Event | None = None,
    state_path: Path | None = None,
    now_provider: Callable[[], datetime] | None = None,
    wait: Callable[[float], None] | None = None,
) -> None:
    """Odpytuje bazę co sekundę i analizuje każdą nową zamkniętą minutę raz."""
    storage = storage or USDJPYStorage()
    stop_event = stop_event or Event()
    state_path = state_path or default_state_path()
    now_provider = now_provider or (lambda: datetime.now(UTC))
    wait = wait or (lambda seconds: stop_event.wait(seconds))
    cursor = None
    cursor_initialized = False
    retry_seconds = config.RETRY_INITIAL_SECONDS
    while not stop_event.is_set():
        try:
            if not cursor_initialized:
                cursor = _initial_cursor(storage, state_path)
                cursor_initialized = True
            now = now_provider()
            if now.tzinfo is None or now.utcoffset() is None:
                raise ValueError("Zegar pętli musi zwracać czas ze strefą.")
            now = now.astimezone(UTC)
            if cursor is None:
                latest = storage.latest_candle_open_epoch()
                if latest is None:
                    wait(config.POLL_INTERVAL_SECONDS)
                    continue
                cursor = latest - config.CANDLE_DURATION_SECONDS
                write_loop_state(state_path, cursor)

            next_open_epoch = cursor + config.CANDLE_DURATION_SECONDS
            next_open = datetime.fromtimestamp(next_open_epoch, UTC)
            if not is_trading_minute(next_open):
                future = expected_candle_opens(
                    next_open,
                    next_open + timedelta(days=config.MARKET_CLOSED_SEARCH_DAYS),
                )
                if not future:
                    wait(config.MARKET_CLOSED_RECHECK_SECONDS)
                    continue
                next_open = future[0]
                next_open_epoch = int(next_open.timestamp())
                cursor = next_open_epoch - config.CANDLE_DURATION_SECONDS
                write_loop_state(state_path, cursor)
                wait(max(0.0, (next_open - now).total_seconds()))
                continue

            closed_at = next_open + timedelta(seconds=config.CANDLE_DURATION_SECONDS)
            deadline = closed_at + timedelta(seconds=config.WAIT_FOR_CANDLE_SECONDS)
            if now < closed_at:
                wait(
                    min(
                        config.POLL_INTERVAL_SECONDS,
                        max(0.1, (closed_at - now).total_seconds()),
                    )
                )
                continue
            if storage.has_candle(next_open_epoch):
                result, saved = analyze_candle(storage, next_open, now)
                if (
                    saved
                    and result["signal"] in {"LONG", "SHORT"}
                    and config.BEEP_ENABLED
                ):
                    play_signal_beep()
                logger.info(
                    "Przetworzono USD/JPY %s: %s (%s).",
                    next_open.isoformat(),
                    result["signal"],
                    "zapisano" if saved else "duplikat",
                )
                cursor = next_open_epoch
                write_loop_state(state_path, cursor)
            elif now >= deadline:
                logger.warning(
                    "Pominięto brakującą minutę USD/JPY: %s; brak świecy po %s s.",
                    next_open.isoformat(),
                    config.WAIT_FOR_CANDLE_SECONDS,
                )
                cursor = next_open_epoch
                write_loop_state(state_path, cursor)
            else:
                wait(config.POLL_INTERVAL_SECONDS)
            retry_seconds = config.RETRY_INITIAL_SECONDS
        except KeyboardInterrupt:
            logger.info("Pętla strategii USD/JPY została zatrzymana.")
            return
        except mysql.connector.Error:
            logger.exception(
                "Błąd bazy w pętli USD/JPY; ponowienie za %.1f s.",
                retry_seconds,
            )
            wait(retry_seconds)
            retry_seconds = min(
                config.RETRY_MAX_SECONDS,
                retry_seconds * config.RETRY_BACKOFF_MULTIPLIER,
            )
        except Exception:
            logger.exception(
                "Błąd pętli USD/JPY; ponowienie za %.1f s.", retry_seconds
            )
            wait(retry_seconds)
            retry_seconds = min(
                config.RETRY_MAX_SECONDS,
                retry_seconds * config.RETRY_BACKOFF_MULTIPLIER,
            )


def run_once(
    storage: USDJPYStorage | None = None,
    now: datetime | None = None,
) -> int:
    """Analizuje najnowszą zamkniętą świecę i drukuje jeden JSON na stdout."""
    storage = storage or USDJPYStorage()
    now = datetime.now(UTC) if now is None else now
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("Czas jednorazowej analizy musi zawierać strefę.")
    latest = storage.latest_candle_open_epoch()
    if latest is None:
        logger.warning(
            "Tabela candles nie zawiera świec USD/JPY; nie wygenerowano sygnału."
        )
        return 2
    opened = datetime.fromtimestamp(latest, UTC)
    result, saved = analyze_candle(storage, opened, now)
    print(
        json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(",", ":")),
        flush=True,
    )
    if saved and result["signal"] in {"LONG", "SHORT"} and config.BEEP_ENABLED:
        play_signal_beep()
    return 0 if saved else 3


class _ArgumentParser(argparse.ArgumentParser):
    """Przekazuje błędne argumenty jako ValueError do wspólnej obsługi main."""

    def error(self, message: str) -> None:
        """Zgłasza błąd składni argumentów."""
        raise ValueError(message)


def main(argv: list[str] | None = None) -> int:
    """Uruchamia pętlę, analizę pojedynczą albo tryb integracji API."""
    parser = _ArgumentParser(description="Strategia mikrotransakcji USD/JPY.")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--loop", action="store_true")
    group.add_argument("--candle-open-epoch", type=int)
    group.add_argument("--api-candle-open-epoch", type=int)
    group.add_argument("--api-candle-open-epochs", nargs="+", type=int)
    logging.basicConfig(level=logging.INFO, stream=sys.stderr)
    try:
        args = parser.parse_args(argv)
        if args.api_candle_open_epochs is not None:
            batch_results = _analyze_api_batch(
                USDJPYStorage(),
                args.api_candle_open_epochs,
                datetime.now(UTC),
            )
            print(
                json.dumps(
                    {"results": batch_results},
                    ensure_ascii=False,
                    allow_nan=False,
                    separators=(",", ":"),
                ),
                flush=True,
            )
            if any("error" in item for item in batch_results):
                return 5
            if not any(item["saved"] for item in batch_results):
                return 3
            return 0 if config.BEEP_ENABLED else 4
        api_mode = args.api_candle_open_epoch is not None
        candle_open_epoch = (
            args.api_candle_open_epoch
            if api_mode
            else args.candle_open_epoch
        )
        if candle_open_epoch is None:
            run_loop()
            return 0
        opened = datetime.fromtimestamp(candle_open_epoch, UTC)
        result, saved = analyze_candle(USDJPYStorage(), opened)
        print(
            json.dumps(
                result,
                ensure_ascii=False,
                allow_nan=False,
                separators=(",", ":"),
            ),
            flush=True,
        )
        if (
            saved
            and result["signal"] in {"LONG", "SHORT"}
            and config.BEEP_ENABLED
            and not api_mode
        ):
            play_signal_beep()
        if api_mode and saved:
            return 0 if config.BEEP_ENABLED else 4
        return 0 if saved else 3
    except KeyboardInterrupt:
        logger.info("Pętla strategii USD/JPY została zatrzymana.")
        return 0
    except Exception:
        logger.exception("Nie udało się uruchomić strategii USD/JPY.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
