"""Sprawdza wyzwalanie XAUUSD i zgodność odpowiedzi POST z klientem."""

import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from fastapi import Request

os.environ.setdefault("MYSQL_HOST", "localhost")
os.environ.setdefault("MYSQL_USER", "test")
os.environ.setdefault("MYSQL_PASSWORD", "test")
os.environ.setdefault("MYSQL_DATABASE", "test")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from strategy_context_registry import load_strategy_context_registry  # noqa: E402
import app  # noqa: E402


def request_and_candle(opened, symbol="XAU/USD", saved=1):
    """Tworzy żądanie z atrapą repozytorium i świecą o podanym otwarciu."""
    repository = Mock()
    repository._is_market_open.return_value = True
    repository.save_ibkr_candle.return_value = (bool(saved), 0)
    state = SimpleNamespace(
        repository=repository,
        candle_strategy_batch_worker=Mock(),
        strategy_ready=True,
        eurusd_strategy=object(), grok45_v2_candles=[],
    )
    request = Request({"type": "http", "app": SimpleNamespace(state=state),
                       "method": "POST", "path": "/api/candles/ibkr", "headers": []})
    candle = app.IBKRCandleRecord(
        symbol=symbol, datetime=opened, open="2500", high="2501",
        low="2499", close="2500", volume="10", bid="2499.9", ask="2500.1",
    )
    return request, candle, repository


@pytest.mark.parametrize(
    "chat_result,claude_result,chat_beep,expected_signal_count",
    [
        (("NONE", False), ("NONE", False), False, 0),
        (("LONG", True), ("NONE", False), True, 1),
        (("NONE", False), ("SHORT", True), False, 1),
        (("LONG", False), ("NONE", False), False, 0),
    ],
)
def test_closed_candle_returns_saved_status_and_preserves_chat_alert(
    chat_result, claude_result, chat_beep, expected_signal_count
):
    """API potwierdza zapis świecy, zachowując istniejący sygnał dźwiękowy."""
    opened = datetime.now(timezone.utc).replace(second=0, microsecond=0) - timedelta(minutes=2)
    request, candle, repository = request_and_candle(opened)

    def run(value):
        repository.save_ibkr_candle.assert_called_once()
        assert value == opened
        return chat_result

    with patch.object(app, "_run_xauusd_strategy", side_effect=run), \
            patch.object(
                app, "_run_claude_xauusd_strategy", return_value=claude_result
            ) as claude, \
            patch.object(app, "Thread") as thread:
        response = app._process_live_ibkr_candle(candle, request)
    assert response.body == f"1\n{expected_signal_count}\n".encode()
    if chat_beep:
        thread.assert_called_once()
        assert thread.call_args.kwargs["kwargs"] == {
            "number_of_beeps": 2, "duration_ms": 100,
        }
    else:
        thread.assert_not_called()
    claude.assert_called_once_with(opened)


def test_legacy_batch_does_not_evaluate_xauusd_strategies():
    """Paczka legacy zapisuje XAU/USD, ale nie odtwarza strategii."""
    latest_open = (
        datetime.now(timezone.utc).replace(second=0, microsecond=0)
        - timedelta(minutes=2)
    )
    candles = [
        app.CandleRecord(
            symbol="XAU/USD",
            datetime=latest_open - timedelta(minutes=1),
            open="2500",
            high="2501",
            low="2499",
            close="2500",
            volume="10",
        ),
        app.CandleRecord(
            symbol="XAU/USD",
            datetime=latest_open,
            open="2500",
            high="2501",
            low="2499",
            close="2500",
            volume="10",
        ),
    ]
    repository = Mock()
    repository._is_market_open.return_value = True
    repository.save_candles.return_value = (0, 2, "czas", 0)
    state = SimpleNamespace(
        repository=repository,
        candle_strategy_batch_worker=Mock(),
        strategy_ready=True,
        eurusd_strategy=Mock(),
        grok45_v2_candles=[],
    )
    request = Request(
        {
            "type": "http",
            "app": SimpleNamespace(state=state),
            "method": "POST",
            "path": "/api/candles/batch",
            "headers": [],
        }
    )
    batch = app.CandleBatch(candles=candles)
    with patch.object(app, "is_monitored_product", return_value=True), \
            patch.object(app, "_run_xauusd_strategy") as chat, \
            patch.object(app, "_run_claude_xauusd_strategy") as claude:
        response = app.save_candle_batch(batch, request)

    assert response.status_code == 200
    assert response.body == b"2\nczas"
    state.candle_strategy_batch_worker.enqueue.assert_not_called()
    chat.assert_not_called()
    claude.assert_not_called()


@pytest.mark.parametrize("saved,minutes,symbol", [(0, 2, "XAU/USD"), (1, 0, "XAU/USD"), (1, 2, "EUR/USD")])
def test_nonqualifying_candles_do_not_trigger(saved, minutes, symbol):
    """Brak zapisu, otwarta świeca i inny instrument nie wyzwalają XAU."""
    opened = datetime.now(timezone.utc).replace(second=0, microsecond=0) - timedelta(minutes=minutes)
    request, candle, _ = request_and_candle(opened, symbol, saved)
    if symbol == "EUR/USD":
        request.app.state.eurusd_strategy = Mock()
        request.app.state.eurusd_strategy.process_candle.return_value = None
    with patch.object(app, "_run_xauusd_strategy") as run, \
            patch.object(app, "_run_claude_xauusd_strategy") as claude, \
            patch.object(app, "Thread"):
        app._process_live_ibkr_candle(candle, request)
    run.assert_not_called()
    claude.assert_not_called()


@pytest.mark.parametrize(
    "code,signal,expected",
    [
        (0, "LONG", ("LONG", True)),
        (0, "NONE", ("NONE", True)),
        (3, "NONE", None),
        (4, "SHORT", ("SHORT", False)),
    ],
)
def test_process_exit_codes(code, signal, expected):
    """Kod procesu oraz JSON odróżniają zapis kierunkowy od duplikatu."""
    opened = datetime.now(timezone.utc)
    result = {"signal": signal}
    with patch.object(
        app.subprocess,
        "run",
        return_value=SimpleNamespace(
            returncode=code, stderr="", stdout=json.dumps(result)
        ),
    ) as run:
        assert app._run_xauusd_strategy(opened) == expected
    assert run.call_args.args[0][-2:] == ["--api-candle-open-epoch", str(int(opened.timestamp()))]
    assert "XAUUSDStrategyV1.py" in run.call_args.args[0][1]


@pytest.mark.parametrize("failure", [
    subprocess.TimeoutExpired("python", 30),
    SimpleNamespace(returncode=1, stderr="błąd"),
])
def test_process_failure_is_logged_without_blocking_client(failure, caplog):
    """Po błędzie zatwierdzona świeca i liczniki pozostają widoczne klientowi."""
    opened = datetime.now(timezone.utc).replace(second=0, microsecond=0) - timedelta(minutes=2)
    request, candle, repository = request_and_candle(opened)
    process = {"side_effect": failure} if isinstance(failure, Exception) else {"return_value": failure}
    with patch.object(app.subprocess, "run", **process), \
            patch.object(app, "_run_claude_xauusd_strategy", return_value=None), \
            patch.object(app, "Thread"):
        response = app._process_live_ibkr_candle(candle, request)
    assert response.status_code == 200 and response.body == b"1\n0\n"
    assert response.headers["X-XAUUSD-Strategy-Error"] == "1"
    assert "Błąd strategii XAUUSD" in caplog.text
    repository.save_ibkr_candle.assert_called_once()


@pytest.mark.parametrize(
    "exit_code,signal,expected",
    [
        (0, "NONE", ("NONE", True)),
        (0, "SHORT", ("SHORT", True)),
        (3, "NONE", None),
        (4, "SHORT", ("SHORT", False)),
    ],
)
def test_claude_strategy_process_exit_code(exit_code, signal, expected):
    """Strategia Claude zwraca kierunek zapisanego sygnału lub brak nowego wpisu."""
    opened = datetime.now(timezone.utc)
    with patch.object(
        app.subprocess, "run",
        return_value=SimpleNamespace(
            returncode=exit_code,
            stderr="",
            stdout=json.dumps({"signal": signal}),
        ),
    ) as run:
        assert app._run_claude_xauusd_strategy(opened) == expected
    command = run.call_args.args[0]
    assert "Claude-sonnet55" in command[1]
    assert command[-2:] == [
        "--api-candle-open-epoch",
        str(int(opened.timestamp())),
    ]


def test_initialize_backfills_xau_with_configured_spread():
    """Inicjalizacja przypisuje XAU/USD jego własny spread."""
    repository = app.MarketDataRepository()
    connection, cursor = Mock(), Mock()
    connection.cursor.return_value = cursor
    cursor.fetchall.return_value = []
    cursor.fetchone.side_effect = lambda: (
        (1,) if cursor.fetchone.call_count <= 6 else None
    )
    with patch.object(app.mysql.connector, "connect", return_value=connection), \
            patch.object(repository, "_migrate_signal_enum"), \
            patch.object(repository, "_migrate_signal_source_timestamp"), \
            patch.object(repository, "_migrate_signal_potention_schema"), \
            patch.object(repository, "_migrate_eurusd_symbol"), \
            patch.object(repository, "_migrate_algorithm_names"), \
            patch.object(repository, "_migrate_algorithms"), \
            patch.object(repository, "_migrate_candle_timestamps"), \
            patch.object(repository, "_migrate_candle_insert_date"), \
            patch.object(repository, "_migrate_prompt_template_version"), \
            patch.object(repository, "_migrate_prompt_encoding"), \
            patch.object(repository, "_ensure_prompt_seed_for_existing_ai_decisions"), \
            patch.object(
                app.MarketDataRepository,
                "_migrate_ai_decisions_prompt_id",
                return_value=0,
            ), \
            patch.object(repository, "_migrate_prompt_template"):
        repository.initialize()
    calls = [call.args for call in cursor.execute.call_args_list
             if "INSERT IGNORE INTO signal_potention" in call.args[0]]
    assert len(calls) == 2
    assert "CASE s.product" in calls[0][0]
    spreads = app.SignalPotentialCalculator.SPREADS_BY_PRODUCT
    expected_xau_pair = ("XAU/USD", spreads["XAU/USD"])
    case_pairs = tuple(
        (calls[0][1][index], calls[0][1][index + 1])
        for index in range(0, 2 * len(spreads), 2)
    )
    assert expected_xau_pair in case_pairs
    assert "INNER JOIN candles_IBKR AS source_candle" in calls[1][0]
    assert calls[1][1] == app.HUMAN_ACTIVE_REFERENCE_STRATEGY_NAMES


def test_initialize_creates_and_seeds_active_prompt():
    """Inicjalizacja tworzy tabelę promptów i dodaje tylko jeden prompt startowy."""
    repository = app.MarketDataRepository()
    connection, cursor = Mock(), Mock()
    connection.cursor.return_value = cursor
    cursor.fetchall.return_value = []
    cursor.fetchone.return_value = ("used_candles",)
    with patch.object(app.mysql.connector, "connect", return_value=connection), \
            patch.object(repository, "_migrate_signal_enum"), \
            patch.object(repository, "_migrate_signal_source_timestamp"), \
            patch.object(repository, "_migrate_signal_potention_schema"), \
            patch.object(repository, "_migrate_eurusd_symbol"), \
            patch.object(repository, "_migrate_algorithm_names"), \
            patch.object(repository, "_migrate_algorithms"), \
            patch.object(repository, "_migrate_candle_timestamps"), \
            patch.object(repository, "_migrate_candle_insert_date"), \
            patch.object(repository, "_migrate_prompt_template_version"), \
            patch.object(repository, "_migrate_prompt_encoding"), \
            patch.object(repository, "_ensure_prompt_seed_for_existing_ai_decisions"), \
            patch.object(repository, "_migrate_prompt_template"), \
            patch.object(
                app.MarketDataRepository,
                "_migrate_ai_decisions_prompt_id",
                return_value=0,
            ), \
            patch.object(repository, "_sync_signal_potention_spreads"), \
            patch.object(app.VerificationPromptStore, "initialize_schema") as init_store, \
            patch.object(repository.signal_potential_calculator, "update_pending"):
        repository.initialize()

    init_store.assert_called_once()
    calls = [call.args for call in cursor.execute.call_args_list]
    assert any("CREATE TABLE IF NOT EXISTS prompts" in call[0] for call in calls)
    assert any(
        "CREATE TABLE IF NOT EXISTS algorithm_prompts" in call[0]
        for call in calls
    )
    assert any(
        "CREATE TABLE IF NOT EXISTS candle_strategy_batch_jobs" in call[0]
        for call in calls
    )
    seed_call = next(
        call for call in calls if "INSERT IGNORE INTO prompts" in call[0]
    )
    assert seed_call[1] == (
        1,
        app.INITIAL_SIGNAL_REVIEW_PROMPT,
        True,
        True,
        True,
        True,
    )
    algorithm_prompt_calls = [
        call for call in calls
        if "INSERT IGNORE INTO algorithm_prompts" in call[0]
    ]
    assert [call[1] for call in algorithm_prompt_calls] == list(
        app.ALGORITHM_PROMPT_SEEDS
    )


def test_ai_decisions_prompt_migration_keeps_unknown_history_nullable():
    """Nie przypisuje starej decyzji promptu, którego nie da się ustalić."""
    cursor = Mock()
    cursor.fetchone.side_effect = [None, None]
    cursor.fetchall.return_value = []

    updated_count = app.MarketDataRepository._migrate_ai_decisions_prompt_id(
        cursor
    )

    executed_queries = [
        call.args[0] for call in cursor.execute.call_args_list
    ]
    assert updated_count == 0
    assert any(
        "ADD COLUMN prompt_id BIGINT UNSIGNED NULL" in query
        for query in executed_queries
    )
    assert not any("UPDATE ai_decisions SET prompt_id" in query
                   for query in executed_queries)
    assert not any(
        "MODIFY COLUMN prompt_id BIGINT UNSIGNED NOT NULL" in query
        for query in executed_queries
    )
    assert any(
        "REFERENCES prompts(id)" in query and "ON DELETE RESTRICT" in query
        for query in executed_queries
    )


def test_ai_verification_metadata_migration_leaves_unknown_history_null():
    """Dodaje kolumny audytowe bez przypisywania fikcyjnych danych historycznych."""
    cursor = Mock()
    cursor.fetchone.side_effect = [None, None, None, None, None]

    app.MarketDataRepository._migrate_ai_verification_metadata(cursor)

    executed_queries = [
        call.args[0] for call in cursor.execute.call_args_list
    ]
    assert sum(
        "ALTER TABLE ai_decisions ADD COLUMN" in query
        for query in executed_queries
    ) == 3
    assert sum(
        "ALTER TABLE ai_verification_jobs ADD COLUMN" in query
        for query in executed_queries
    ) == 2
    assert not any(
        "UPDATE ai_decisions SET provider_id" in query
        or "UPDATE ai_decisions SET model_id" in query
        or "UPDATE ai_decisions SET verified_at_utc" in query
        for query in executed_queries
    )


def test_existing_decisions_without_prompt_one_block_seed_recreation():
    """Nie odtwarza promptu startowego przed migracją starych decyzji."""
    cursor = Mock()
    cursor.fetchone.side_effect = [(1,), (1,), None]

    with pytest.raises(RuntimeError, match="prompts.id=1"):
        app.MarketDataRepository._ensure_prompt_seed_for_existing_ai_decisions(
            cursor
        )

    assert len(cursor.execute.call_args_list) == 3


def test_migrate_prompt_template_version_adds_version_column():
    """Migracja dodaje numer wersji do istniejącej tabeli promptów."""
    repository = app.MarketDataRepository()
    cursor = Mock()
    cursor.fetchone.return_value = None

    repository._migrate_prompt_template_version(cursor)

    assert any(
        "ADD COLUMN prompt_template_version" in call.args[0]
        for call in cursor.execute.call_args_list
    )


def test_migrate_prompt_encoding_converts_legacy_column():
    """Migracja zmienia kodowanie starej kolumny prompt na utf8mb4."""
    repository = app.MarketDataRepository()
    cursor = Mock()
    cursor.fetchone.return_value = (
        "prompt",
        "longtext",
        "latin1_swedish_ci",
        "NO",
        "",
        None,
        "",
        "",
        "",
    )

    repository._migrate_prompt_encoding(cursor)

    assert any(
        "CHARACTER SET utf8mb4" in call.args[0]
        for call in cursor.execute.call_args_list
    )


def test_migrate_prompt_template_updates_only_outdated_seed():
    """Migracja zapisuje nowy prompt tylko dla wiersza ze starszą wersją."""
    repository = app.MarketDataRepository()
    cursor = Mock()

    repository._migrate_prompt_template(cursor)

    update_call = cursor.execute.call_args
    assert "WHERE id = %s AND prompt_template_version < %s" in update_call.args[0]
    assert update_call.args[1] == (
        app.INITIAL_SIGNAL_REVIEW_PROMPT,
        app.PROMPT_TEMPLATE_VERSION,
        1,
        app.PROMPT_TEMPLATE_VERSION,
    )


def test_migrate_prompt_used_candles_marks_existing_seed_prompt_true():
    """Migracja dodaje flagę i włącza ją dla istniejącego promptu startowego."""
    repository = app.MarketDataRepository()
    cursor = Mock()
    cursor.fetchone.return_value = None

    repository._migrate_prompt_used_candles(cursor)

    calls = [call.args for call in cursor.execute.call_args_list]
    assert any("ADD COLUMN used_candles" in call[0] for call in calls)
    assert (
        "UPDATE prompts SET used_candles = TRUE WHERE id = %s",
        (1,),
    ) in calls


def test_migrate_algorithms_creates_foreign_key_and_seeds_registry():
    """Tworzy rejestr, wiąże prompty kluczem obcym i dodaje wpisy startowe."""
    repository = app.MarketDataRepository()
    cursor = Mock()
    cursor.fetchall.side_effect = [
        [(1,), (2,), (3,)],
        [],
        [(1,)],
    ]
    cursor.fetchone.return_value = (1,)

    repository._migrate_algorithms(cursor)

    calls = [call.args for call in cursor.execute.call_args_list]
    create_call = next(
        call for call in calls
        if "CREATE TABLE IF NOT EXISTS algorithms" in call[0]
    )
    assert "REFERENCES algorithm_prompts(id)" in create_call[0]
    assert "UNIQUE KEY uq_algorithms_name (name)" in create_call[0]
    seed_calls = [
        call for call in calls if "INSERT INTO algorithms" in call[0]
    ]
    assert [call[1] for call in seed_calls] == list(
        app.ALGORITHM_REGISTRY_SEEDS
    )


def test_migrate_algorithms_fails_when_a_required_prompt_is_missing():
    """Nie tworzy powiązań, jeśli brakuje któregoś wymaganego promptu."""
    repository = app.MarketDataRepository()
    cursor = Mock()
    cursor.fetchall.return_value = [(1,), (2,)]

    with pytest.raises(RuntimeError, match="algorithm_prompts.id: 3"):
        repository._migrate_algorithms(cursor)

    assert not any(
        "CREATE TABLE IF NOT EXISTS algorithms" in call.args[0]
        for call in cursor.execute.call_args_list
    )


def test_algorithm_registry_seed_covers_all_ai_strategy_contexts():
    """Rejestr startowy obejmuje każdą strategię AI aktywną w kodzie."""
    api_directory = Path(__file__).resolve().parents[1]
    source_algorithm_names = set(
        load_strategy_context_registry(api_directory)
    )
    seeded_ai_names = {
        name
        for name, _, _, algorithm_type, _, _ in app.ALGORITHM_REGISTRY_SEEDS
        if algorithm_type == "AI"
    }

    assert source_algorithm_names <= seeded_ai_names


def test_register_algorithm_uses_the_supplied_prompt_id():
    """Rejestracja przyszłego algorytmu nie zakłada domyślnego promptu."""
    cursor = Mock()

    app.MarketDataRepository.register_algorithm(
        cursor,
        "NewModel/BTCUSDStrategyV1",
        "NewModel",
        "BTC/USD",
        "AI",
        7,
    )

    assert cursor.execute.call_args.args[1] == (
        "NewModel/BTCUSDStrategyV1",
        "NewModel",
        "BTC/USD",
        "AI",
        7,
        True,
    )


def test_register_algorithm_can_disable_verification_for_future_ai_strategies():
    """Pozwala oznaczyć nową strategię AI jako niewymagającą weryfikacji."""
    cursor = Mock()

    app.MarketDataRepository.register_algorithm(
        cursor,
        "NewModel/UnverifiedStrategyV1",
        "NewModel",
        "BTC/USD",
        "AI",
        7,
        False,
    )

    assert cursor.execute.call_args.args[1][-1] is False


def test_migrate_algorithm_verification_flag_sets_type_based_defaults():
    """Ustawia bezpieczne wartości początkowe dla istniejących algorytmów."""
    cursor = Mock()
    cursor.fetchone.return_value = None

    app.MarketDataRepository._migrate_algorithm_ai_verification_enabled(
        cursor
    )

    statements = [call.args[0] for call in cursor.execute.call_args_list]
    assert "ALTER TABLE algorithms" in statements[1]
    assert "SET ai_verification_enabled = (`type` <> 'HUMAN')" in statements[2]


def test_verification_prompt_defaults_skip_disabled_algorithms():
    """Nie przypisuje domyślnych promptów algorytmom bez weryfikacji."""
    cursor = Mock()
    cursor.fetchall.return_value = []

    app.VerificationPromptStore._assign_defaults(cursor, ["groq"])

    prompt_query = cursor.execute.call_args.args[0]
    assert "algorithm.ai_verification_enabled = TRUE" in prompt_query


def test_unexpected_strategy_failure_is_isolated(caplog):
    """Nieprzewidziany wyjątek analizy nie przerywa pobierania produktów."""
    opened = datetime.now(timezone.utc).replace(second=0, microsecond=0) - timedelta(minutes=2)
    request, candle, _ = request_and_candle(opened)
    with patch.object(app, "_run_xauusd_strategy", side_effect=ValueError("test")), \
            patch.object(app, "_run_claude_xauusd_strategy", return_value=None), \
            patch.object(app, "Thread"):
        response = app._process_live_ibkr_candle(candle, request)
    assert response.status_code == 200 and response.body == b"1\n0\n"
    assert response.headers["X-XAUUSD-Strategy-Error"] == "1"
    assert "Błąd strategii XAUUSD" in caplog.text


def test_claude_strategy_failure_is_reported_without_reverting_candle(caplog):
    """Awaria Claude ma osobny nagłówek i nie cofa zapisu świecy."""
    opened = datetime.now(timezone.utc).replace(second=0, microsecond=0) - timedelta(minutes=2)
    request, candle, repository = request_and_candle(opened)
    with patch.object(app, "_run_xauusd_strategy", return_value=None), \
            patch.object(
                app,
                "_run_claude_xauusd_strategy",
                side_effect=app.XAUUSDStrategyError("błąd testowy"),
            ), \
            patch.object(app, "Thread"):
        response = app._process_live_ibkr_candle(candle, request)
    assert response.status_code == 200 and response.body == b"1\n0\n"
    assert response.headers["X-Claude-XAUUSD-Strategy-Error"] == "1"
    assert "Błąd strategii Claude XAU/USD" in caplog.text
