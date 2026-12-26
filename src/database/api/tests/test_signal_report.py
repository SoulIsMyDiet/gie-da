"""Sprawdza dane zwracane do tabeli sygnałów aplikacji Windows."""

from __future__ import annotations

import json
import os
import sqlite3
import sys
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("MYSQL_HOST", "localhost")
os.environ.setdefault("MYSQL_USER", "test")
os.environ.setdefault("MYSQL_PASSWORD", "test")
os.environ.setdefault("MYSQL_DATABASE", "test")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import (  # noqa: E402
    GROK45_V2_STRATEGY_NAME,
    MarketDataRepository,
    _build_signal_ai_decision_filter,
    signal_ai_verifications,
    signal_report,
    signal_report_options,
)


def _create_signal_decision_connection() -> sqlite3.Connection:
    """Tworzy małą bazę SQLite do sprawdzenia warunków filtra SQL."""
    connection = sqlite3.connect(":memory:")
    connection.executescript(
        """
        CREATE TABLE signals (
            id INTEGER PRIMARY KEY,
            algorithm_name TEXT NOT NULL
        );
        CREATE TABLE algorithms (
            name TEXT PRIMARY KEY,
            ai_verification_enabled INTEGER NOT NULL
        );
        CREATE TABLE transactions (
            id INTEGER PRIMARY KEY,
            signal_id INTEGER NOT NULL,
            verifier_id TEXT NOT NULL
        );
        CREATE TABLE ai_decisions (
            id INTEGER PRIMARY KEY,
            transaction_id INTEGER NOT NULL,
            version INTEGER NOT NULL,
            provider_id TEXT,
            ai_name TEXT NOT NULL,
            ai_decision TEXT NOT NULL
        );
        CREATE TABLE ai_verifier_summary (
            signal_id INTEGER PRIMARY KEY,
            decisions TEXT NOT NULL
        );
        """
    )
    connection.executemany(
        "INSERT INTO signals (id, algorithm_name) VALUES (?, ?)",
        [
            *((signal_id, "verified") for signal_id in range(1, 9)),
            (9, "human/randomStrategyV1"),
            (10, "human/simpleStrategyV1"),
            (11, "human/simpleStrategyV2"),
            (12, "future/no-verification"),
            (13, "unregistered/no-verification"),
        ],
    )
    connection.executemany(
        "INSERT INTO algorithms (name, ai_verification_enabled) "
        "VALUES (?, ?)",
        [
            ("verified", 1),
            ("human/randomStrategyV1", 0),
            ("human/simpleStrategyV1", 0),
            ("human/simpleStrategyV2", 0),
            ("future/no-verification", 0),
        ],
    )
    transaction_rows = [
        (11, 1, "claude_sonnet55"),
        (12, 1, "groq"),
        (21, 2, "claude_sonnet55"),
        (22, 2, "groq"),
        (31, 3, "claude_sonnet55"),
        (32, 3, "groq"),
        (41, 4, "legacy"),
        (61, 6, "claude_sonnet55"),
        (62, 6, "groq"),
        (71, 7, "claude_sonnet55"),
        (72, 7, "claude_sonnet55"),
        (73, 7, "groq"),
        (81, 8, "claude_sonnet55"),
    ]
    connection.executemany(
        "INSERT INTO transactions (id, signal_id, verifier_id) "
        "VALUES (?, ?, ?)",
        transaction_rows,
    )
    decision_rows = [
        (111, 11, 1, "claude_sonnet55", "Claude", "accept"),
        (112, 12, 1, "groq", "Qwen", "decline"),
        (121, 21, 1, "claude_sonnet55", "Claude", "decline"),
        (122, 22, 1, "groq", "Qwen", "decline"),
        (131, 31, 1, "claude_sonnet55", "Claude", "accept"),
        (132, 32, 1, "groq", "Qwen", "accept"),
        (141, 41, 1, None, "Claude", "accept"),
        (161, 61, 1, "claude_sonnet55", "Claude", "decline"),
        (162, 62, 1, "groq", "Qwen", "accept"),
        (171, 71, 1, "claude_sonnet55", "Claude", "decline"),
        (172, 72, 1, "claude_sonnet55", "Claude", "accept"),
        (173, 73, 1, "groq", "Qwen", "decline"),
        (181, 81, 1, "claude_sonnet55", "Claude", "accept"),
        (182, 81, 2, "claude_sonnet55", "Claude", "decline"),
    ]
    connection.executemany(
        "INSERT INTO ai_decisions "
        "(id, transaction_id, version, provider_id, ai_name, ai_decision) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        decision_rows,
    )
    summary_rows = [
        (1, '{"Claude":"TAK","Qwen":"NIE"}'),
        (2, '{"Claude":"NIE","Qwen":"NIE"}'),
        (3, '{"Claude":"TAK","Qwen":"TAK"}'),
        (4, '{"Claude":"TAK"}'),
        (5, "{}"),
        (6, '{"Claude":"NIE","Qwen":"TAK"}'),
        (7, '{"Claude":"TAK","Qwen":"NIE"}'),
        (8, '{"Claude":"NIE"}'),
        (9, "{}"),
        (10, "{}"),
        (11, "{}"),
        (12, "{}"),
        (13, "{}"),
    ]
    connection.executemany(
        "INSERT INTO ai_verifier_summary (signal_id, decisions) "
        "VALUES (?, ?)",
        summary_rows,
    )
    connection.create_function(
        "JSON_SEARCH",
        3,
        lambda value, _mode, target: (
            "$"
            if target in json.loads(value).values()
            else None
        ),
    )
    connection.create_function(
        "JSON_LENGTH",
        1,
        lambda value: len(json.loads(value)),
    )
    return connection


def _matching_signal_ids(
    connection: sqlite3.Connection, selected_decisions: list[str]
) -> list[int]:
    """Wykonuje wygenerowany predykat na przykładowych decyzjach sygnałów."""
    predicate, parameters = _build_signal_ai_decision_filter(
        selected_decisions,
        [
            ("claude_sonnet55", "Claude"),
            ("groq", "Qwen"),
        ],
    )
    assert predicate is not None
    cursor = connection.execute(
        "SELECT s.id FROM signals AS s "
        "LEFT JOIN ai_verifier_summary AS ai_verifier_summary "
        "ON ai_verifier_summary.signal_id = s.id "
        f"WHERE {predicate.replace('%s', '?')} ORDER BY s.id",
        tuple(parameters),
    )
    return [int(row[0]) for row in cursor.fetchall()]


def test_signal_report_returns_aggregated_decision_without_price() -> None:
    """Zwraca decyzję zagregowaną, pomija cenę i nie duplikuje sygnałów."""
    connection = Mock()
    cursor = Mock()
    connection.cursor.return_value = cursor
    cursor.fetchall.return_value = [
        (
            42,
            datetime(2026, 11, 18, 12, 30, 0),
            "EUR/USD",
            "long",
            "Chat-gpt6/EURUSDStrategyV1",
            '{"Qwen":"TAK","Claude":"NIE"}',
            "--",
            250,
            '{"reason":"test"}',
            "0.25000",
            "3.25000",
            "0.25000",
            "3.25000",
            1,
        )
    ]
    repository = MarketDataRepository.__new__(MarketDataRepository)
    repository.database_settings = {}

    with patch("app.mysql.connector.connect", return_value=connection):
        (
            rows,
            has_next_page,
            page_count,
            average_saldo_summary,
            max_profit_summary,
        ) = repository.fetch_signal_page(0)

    assert not has_next_page
    assert page_count == 1
    assert rows == [
        (
            "42",
            "2026-11-18 12:30:00",
            "EUR/USD",
            "long",
            "Chat-gpt6/EURUSDStrategyV1",
            '{"Qwen":"TAK","Claude":"NIE"}',
            "--",
            "250",
            '{"reason":"test"}',
            "0.25000",
            "3.25000",
        )
    ]
    assert average_saldo_summary == "0.25000"
    assert max_profit_summary == "3.25000"
    query = cursor.execute.call_args.args[0]
    assert "COUNT(*) OVER()" in query
    assert "AVG(p.average_saldo_20_minutes) OVER()" in query
    assert "SUM(p.`100zl_deal_20`) OVER()" in query
    assert "LEFT JOIN signal_potention AS p ON p.signal_id = s.id" in query
    assert "p.`100zl_deal_20`" in query
    assert "CAST(s.price AS CHAR)" not in query
    assert "JSON_OBJECTAGG" in query
    assert "GROUP BY t.signal_id, t.verifier_id, verifier_name" in query
    assert "ad.provider_id, t.verifier_id" in query
    assert "THEN 'Gemini'" in query
    # Skróty są tylko etykietami; identyfikatory są rozpoznawane po pełnych nazwach.
    assert "THEN 'ORouter'" in query
    assert "THEN 'CFlare'" in query
    assert "= 'openrouter'" in query
    assert "= 'cloudflare'" in query
    assert "ad.ai_decision = 'accept'" in query
    assert "WHEN SUM(verifier_totals.accept_count) > 0" in query
    assert "ELSE 'OCZEKUJE'" in query


def test_signal_report_recovers_grok_name_from_legacy_spread_value() -> None:
    """Rozpoznaje stare rekordy, w których spread trafił do nazwy Groka."""
    connection = Mock()
    cursor = Mock()
    connection.cursor.return_value = cursor
    cursor.fetchall.return_value = [
        (
            43,
            datetime(2026, 11, 27, 14, 53, 0),
            "EUR/USD",
            "short",
            GROK45_V2_STRATEGY_NAME,
            "OCZEKUJE",
            "--",
            100,
            (
                '{"instrument":"EUR/USD","price":1.095,"timestamp":1795787580,'
                '"signal":"SHORT","parameters":{"ema9":1.095}}'
            ),
            "",
            "",
            "",
            "",
            1,
        )
    ]
    repository = MarketDataRepository.__new__(MarketDataRepository)
    repository.database_settings = {}

    with patch("app.mysql.connector.connect", return_value=connection):
        rows, _, _, _, _ = repository.fetch_signal_page(0)

    assert rows[0][4] == GROK45_V2_STRATEGY_NAME
    query, parameters = cursor.execute.call_args.args
    assert "REGEXP '^[0-9]+([.][0-9]+)?$'" in query
    assert "JSON_CONTAINS_PATH" in query
    assert parameters[0] == GROK45_V2_STRATEGY_NAME


def test_signal_report_returns_total_page_count_from_existing_query() -> None:
    """Liczy łączną liczbę stron w tym samym zapytaniu co stronę sygnałów."""
    connection = Mock()
    cursor = Mock()
    connection.cursor.return_value = cursor
    row = (
        42,
        datetime(2026, 11, 18, 12, 30, 0),
        "EUR/USD",
        "long",
        "Chat-gpt6/EURUSDStrategyV1",
        "OCZEKUJE",
        "--",
        250,
        '{"reason":"test"}',
        "0.50000",
        "3.25000",
        "0.50000",
        "42.25000",
        25,
    )
    cursor.fetchall.return_value = [row] * 13
    repository = MarketDataRepository.__new__(MarketDataRepository)
    repository.database_settings = {}

    with patch("app.mysql.connector.connect", return_value=connection):
        rows, has_next_page, page_count, _, _ = (
            repository.fetch_signal_page(0)
        )

    assert len(rows) == 12
    assert has_next_page
    assert page_count == 3
    connection.close.assert_called_once()


def test_signal_report_endpoint_includes_total_page_count() -> None:
    """Przekazuje całkowitą liczbę stron w nagłówku odpowiedzi TSV."""
    repository = Mock()
    repository.fetch_signal_page.return_value = ([], False, 3, "", "")
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(repository=repository))
    )

    response = signal_report(request, page=0)

    assert response.body.decode() == "0\n3\n\n"
    repository.fetch_signal_page.assert_called_once()


def test_signal_report_endpoint_forwards_signal_id_filter() -> None:
    """Przekazuje ID linku do istniejącego raportu sygnałów."""
    repository = Mock()
    repository.fetch_signal_page.return_value = ([], False, 1, "", "")
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(repository=repository))
    )

    response = signal_report(request, page=0, signal_id=["42"])

    assert response.status_code == 200
    filters = repository.fetch_signal_page.call_args.args[3]
    assert filters["signal_id"] == ["42"]


def test_signal_report_applies_date_product_algorithm_ai_and_profit_filters() -> None:
    """Filtruje sygnały po datach, opcjach i dodatnim wyniku obejmującym zero."""
    connection = Mock()
    cursor = Mock()
    connection.cursor.return_value = cursor
    cursor.fetchall.return_value = []
    repository = MarketDataRepository.__new__(MarketDataRepository)
    repository.database_settings = {}

    with patch("app.mysql.connector.connect", return_value=connection):
        rows, has_next_page, page_count, _, _ = repository.fetch_signal_page(
            2,
            date(2026, 11, 1),
            date(2026, 11, 30),
            {
                "product": ["USD/MXN"],
                "algorithm": ["Claude-sonnet55/USDJPYStrategyV1"],
                "ai_decision": ["any_yes"],
                "deal_20_sign": ["positive"],
            },
        )

    query, parameters = cursor.execute.call_args.args
    assert "s.`datetime` >= %s" in query
    assert "s.`datetime` < %s" in query
    assert "s.product IN (%s)" in query
    assert "ELSE s.algorithm_name" in query and "IN (%s)" in query
    assert "JSON_SEARCH(ai_verifier_summary.decisions" in query
    assert "signal_algorithm.ai_verification_enabled = FALSE" in query
    assert "p.`100zl_deal_20` >= 0" in query
    assert parameters == (
        GROK45_V2_STRATEGY_NAME,
        date(2026, 11, 1),
        date(2026, 12, 1),
        "USD/MXN",
        GROK45_V2_STRATEGY_NAME,
        "Claude-sonnet55/USDJPYStrategyV1",
        13,
        24,
    )
    assert rows == []
    assert not has_next_page
    assert page_count == 1


def test_signal_report_filters_individual_verifiers_and_latest_decisions() -> None:
    """Rozróżnia weryfikatorów, brak odpowiedzi i najnowszą wersję decyzji."""
    connection = _create_signal_decision_connection()
    try:
        assert _matching_signal_ids(
            connection, ["verifier_accept:claude_sonnet55"]
        ) == [1, 3, 4, 7, 9, 10, 11, 12]
        assert _matching_signal_ids(
            connection, ["verifier_decline:claude_sonnet55"]
        ) == [2, 6, 8, 9, 10, 11, 12]
        assert _matching_signal_ids(
            connection, ["verifier_decline:groq"]
        ) == [1, 2, 7, 9, 10, 11, 12]
        assert _matching_signal_ids(
            connection,
            [
                "verifier_decline:claude_sonnet55",
                "verifier_decline:groq",
            ],
        ) == [2, 9, 10, 11, 12]
        assert 4 not in _matching_signal_ids(
            connection, ["verifier_decline:groq"]
        )
        assert 5 not in _matching_signal_ids(
            connection, ["verifier_decline:claude_sonnet55"]
        )
    finally:
        connection.close()


def test_signal_report_combines_selected_verifier_and_legacy_options() -> None:
    """Łączy kryteria OR-em, a wiele opcji NIE wymaga zgodnych odmów."""
    connection = _create_signal_decision_connection()
    try:
        accepted_by_either = _matching_signal_ids(
            connection,
            ["verifier_accept:claude_sonnet55", "verifier_accept:groq"],
        )
        assert accepted_by_either == [1, 3, 4, 6, 7, 9, 10, 11, 12]

        mixed_selection = _matching_signal_ids(
            connection,
            ["verifier_accept:claude_sonnet55", "verifier_decline:groq"],
        )
        assert mixed_selection == [1, 2, 3, 4, 7, 9, 10, 11, 12]
        assert len(mixed_selection) == len(set(mixed_selection))

        assert _matching_signal_ids(connection, ["any_yes"]) == [
            1, 3, 4, 6, 7, 9, 10, 11, 12
        ]
        assert _matching_signal_ids(connection, ["all_yes"]) == [
            3, 4, 9, 10, 11, 12
        ]
        assert _matching_signal_ids(connection, ["all_no"]) == [
            2, 8, 9, 10, 11, 12
        ]
        assert _matching_signal_ids(
            connection, ["any_yes", "verifier_decline:claude_sonnet55"]
        ) == [1, 2, 3, 4, 6, 7, 8, 9, 10, 11, 12]
    finally:
        connection.close()


def test_signal_report_skips_decision_filter_only_for_disabled_algorithms() -> None:
    """Ignoruje decyzje wyłącznie dla jawnie wyłączonych algorytmów."""
    connection = _create_signal_decision_connection()
    try:
        selected_accept = _matching_signal_ids(
            connection, ["verifier_accept:claude_sonnet55"]
        )
        selected_decline = _matching_signal_ids(
            connection, ["verifier_decline:claude_sonnet55"]
        )

        assert {9, 10, 11, 12}.issubset(selected_accept)
        assert {9, 10, 11, 12}.issubset(selected_decline)
        assert 5 not in selected_accept
        assert 5 not in selected_decline
        assert 13 not in selected_accept
        assert 13 not in selected_decline
    finally:
        connection.close()


def test_signal_report_uses_parameterized_verifier_filters_in_main_query() -> None:
    """Przekazuje dostawcę i decyzję jako parametry, bez łączenia wierszy."""
    connection = Mock()
    cursor = Mock()
    connection.cursor.return_value = cursor
    cursor.fetchall.return_value = []
    repository = MarketDataRepository.__new__(MarketDataRepository)
    repository.database_settings = {}

    with patch("app.mysql.connector.connect", return_value=connection), patch.object(
        MarketDataRepository,
        "configured_verifier_providers",
        return_value=[
            ("claude_sonnet55", "Claude"),
            ("groq", "Qwen"),
        ],
    ):
        repository.fetch_signal_page(
            0,
            filters={
                "ai_decision": [
                    "verifier_accept:claude_sonnet55",
                    "verifier_decline:groq",
                ]
            },
        )

    query, parameters = cursor.execute.call_args.args
    assert "EXISTS (" in query
    assert "selected_transaction.signal_id = s.id" in query
    assert "selected_decision.ai_decision = %s" in query
    assert "OR" in query
    assert parameters == (
        GROK45_V2_STRATEGY_NAME,
        "claude_sonnet55",
        "Claude",
        "accept",
        "groq",
        "Qwen",
        "decline",
        "groq",
        "Qwen",
        "accept",
        13,
        0,
    )


def test_signal_report_filters_direction_and_strict_stat_signs() -> None:
    """Rozróżnia wyniki dodatnie i ujemne, pomijając zera oraz braki."""
    connection = Mock()
    cursor = Mock()
    connection.cursor.return_value = cursor
    cursor.fetchall.return_value = []
    repository = MarketDataRepository.__new__(MarketDataRepository)
    repository.database_settings = {}

    with patch("app.mysql.connector.connect", return_value=connection):
        repository.fetch_signal_page(
            0,
            filters={
                "signal_direction": ["long"],
                "average_saldo_20_sign": ["positive", "negative"],
                "max_profit_20_sign": ["positive", "negative"],
            },
        )

    query, parameters = cursor.execute.call_args.args
    assert "LOWER(s.`signal`) IN (%s)" in query
    assert "p.average_saldo_20_minutes > 0" in query
    assert "p.average_saldo_20_minutes < 0" in query
    assert "p.`100zl_deal_20` > 0" in query
    assert "p.`100zl_deal_20` < 0" in query
    assert "p.average_saldo_20_minutes >= 0" not in query
    assert "p.`100zl_deal_20` >= 0" not in query
    assert parameters == (
        GROK45_V2_STRATEGY_NAME,
        "long",
        13,
        0,
    )


def test_signal_report_can_fetch_a_specific_signal_id() -> None:
    """Filtr ID zwraca wpis wskazanego sygnału przez istniejący raport."""
    connection = Mock()
    cursor = Mock()
    connection.cursor.return_value = cursor
    cursor.fetchall.return_value = []
    repository = MarketDataRepository.__new__(MarketDataRepository)
    repository.database_settings = {}

    with patch("app.mysql.connector.connect", return_value=connection):
        repository.fetch_signal_page(
            0,
            filters={"signal_id": ["987654"]},
        )

    query, parameters = cursor.execute.call_args.args
    assert "s.id IN (%s)" in query
    assert parameters == (GROK45_V2_STRATEGY_NAME, "987654", 13, 0)


def test_signal_report_rejects_invalid_signal_id_filter() -> None:
    """Odrzuca ID niebędące dodatnią liczbą przed wykonaniem zapytania."""
    repository = MarketDataRepository.__new__(MarketDataRepository)
    repository.database_settings = {}

    with patch("app.mysql.connector.connect") as connect:
        try:
            repository.fetch_signal_page(
                0,
                filters={"signal_id": ["42 OR 1=1"]},
            )
        except ValueError as error:
            assert "ID sygnału" in str(error)
        else:
            raise AssertionError(
                "Nieprawidłowy ID sygnału został zaakceptowany."
            )

    connect.assert_not_called()


def test_signal_report_options_returns_dynamic_verifier_decisions() -> None:
    """Udostępnia produkty, algorytmy i decyzje skonfigurowanych weryfikatorów."""
    connection = Mock()
    cursor = Mock()
    connection.cursor.return_value = cursor
    cursor.fetchall.side_effect = [
        [("EUR/USD",), ("USD/MXN",)],
        [("Claude-sonnet55/USDJPYStrategyV1",)],
    ]
    repository = MarketDataRepository.__new__(MarketDataRepository)
    repository.database_settings = {}

    with patch("app.mysql.connector.connect", return_value=connection), patch.object(
        MarketDataRepository,
        "configured_verifier_providers",
        return_value=[
            ("groq", "Qwen 3.8 27B (Groq)"),
            ("claude_sonnet55", "Claude Sonnet 5.5 (Anthropic)"),
        ],
    ):
        options = repository.fetch_signal_report_options()

    assert options == {
        "product": [("EUR/USD", "EUR/USD"), ("USD/MXN", "USD/MXN")],
        "algorithm": [
            (
                "Claude-sonnet55/USDJPYStrategyV1",
                "Claude-sonnet55/USDJPYStrategyV1",
            )
        ],
        "ai_decision": [
            ("verifier_accept:groq", "Qwen 3.8 27B (Groq): TAK"),
            ("verifier_decline:groq", "Qwen 3.8 27B (Groq): NIE"),
            (
                "verifier_accept:claude_sonnet55",
                "Claude Sonnet 5.5 (Anthropic): TAK",
            ),
            (
                "verifier_decline:claude_sonnet55",
                "Claude Sonnet 5.5 (Anthropic): NIE",
            ),
        ],
    }
    assert cursor.execute.call_count == 2


def test_signal_report_options_endpoint_encodes_verifier_labels() -> None:
    """Serializuje wartości i etykiety nowych opcji filtra w TSV."""
    repository = Mock()
    repository.fetch_signal_report_options.return_value = {
        "product": [("EUR/USD", "EUR/USD")],
        "algorithm": [],
        "ai_decision": [("verifier_accept:groq", "Qwen: TAK")],
    }
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(repository=repository))
    )

    response = signal_report_options(request)

    assert response.body.decode() == (
        "product\tEUR%2FUSD\tEUR%2FUSD\n"
        "ai_decision\tverifier_accept%3Agroq\tQwen%3A%20TAK"
    )


def test_signal_potential_returns_status_and_all_60_candle_balances() -> None:
    """Zwraca status obliczeń i salda pojedynczych świec dla wykresu."""
    connection = Mock()
    cursor = Mock()
    connection.cursor.return_value = cursor
    expected_values = (
        "0.00100",
        "3",
        "3.00000",
        "0.00030",
        "4",
        "0.00200",
        "6.00000",
        "0.00050",
        "0.00150",
        "1",
        *[str(index) for index in range(1, 61)],
        "1",
    )
    cursor.fetchone.return_value = expected_values
    repository = MarketDataRepository.__new__(MarketDataRepository)
    repository.database_settings = {}

    with patch("app.mysql.connector.connect", return_value=connection):
        details = repository.fetch_signal_potential(42)

    assert details == expected_values
    assert len(details) == 71
    query = cursor.execute.call_args.args[0]
    for candle_number in (1, 20, 60):
        assert f"CAST(p.`saldo{candle_number}can` AS CHAR)" in query
    assert "CAST(p.potential_calculated AS CHAR)" in query
    assert "CAST(p.average_saldo_20_minutes AS CHAR)" in query
    assert "CAST(p.average_saldo_60_minutes AS CHAR)" in query
    assert "LEFT JOIN signal_potention AS p ON p.signal_id = s.id" in query


def test_signal_potential_returns_unavailable_for_existing_signal_without_quotes(
) -> None:
    """Nie zwraca 404 dla sygnału, którego świeca nie ma bid/ask."""
    connection = Mock()
    cursor = Mock()
    connection.cursor.return_value = cursor
    cursor.fetchone.return_value = (
        *([None] * 9),
        "0",
        *([None] * 60),
        "0",
    )
    repository = MarketDataRepository.__new__(MarketDataRepository)
    repository.database_settings = {}

    with patch("app.mysql.connector.connect", return_value=connection):
        details = repository.fetch_signal_potential(42)

    assert details is not None
    assert len(details) == 71
    assert details[9] == "0"
    assert details[-1] == "0"
    assert all(value == "" for value in details[:9])


def test_signal_ai_verifications_returns_latest_result_for_each_mode() -> None:
    """Zwraca wszystkie skonfigurowane modele bez filtrowania dostawców."""
    connection = Mock()
    cursor = Mock()
    connection.cursor.return_value = cursor
    expected_verifications = [
        (provider_name, mode, decision, "Powód decyzji.")
        for provider_name in (
            "Claude Sonnet 5.5 (Anthropic)",
            "Gemini 3.8 Flash (Google)",
            "GPT OSS 120B (Cloudflare)",
            "NVIDIA Nemotron 3.5 Lightning (OpenRouter)",
            "Qwen 3.8 27B (Groq)",
        )
        for mode, decision in (
            ("aggressive", "accept"),
            ("moderate", "decline"),
        )
    ]
    cursor.fetchall.return_value = expected_verifications
    repository = MarketDataRepository.__new__(MarketDataRepository)
    repository.database_settings = {}

    with patch("app.mysql.connector.connect", return_value=connection):
        verifications = repository.fetch_signal_ai_verifications(42)

    assert verifications == expected_verifications
    query, parameters = cursor.execute.call_args.args
    assert "FROM `transactions` AS transaction_record" in query
    assert "JOIN ai_decisions AS decision" in query
    assert "MAX(`version`) AS latest_version" in query
    assert "WHERE transaction_record.signal_id = %s" in query
    assert "decision.ai_decision_reason_msg" in query
    assert parameters == (42,)
    cursor.close.assert_called_once()
    connection.close.assert_called_once()


def test_signal_ai_verifications_endpoint_encodes_rows_and_empty_results() -> None:
    """Koduje separatory w powodach i zwraca pustą treść bez wyników."""
    repository = Mock()
    repository.fetch_signal_ai_verifications.return_value = [
        ("Claude", "aggressive", "accept", "Tak\t\n"),
        ("Grok", "moderate", "decline", "Brak potwierdzenia"),
    ]
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(repository=repository))
    )

    response = signal_ai_verifications(request, signal_id=42)

    assert response.body.decode() == (
        "Claude\taggressive\taccept\tTak%09%0A\n"
        "Grok\tmoderate\tdecline\tBrak%20potwierdzenia"
    )
    repository.fetch_signal_ai_verifications.return_value = []
    empty_response = signal_ai_verifications(request, signal_id=43)
    assert empty_response.body == b""


def test_signal_potential_schema_migrates_60_minute_datetime_to_rank() -> None:
    """Zmienia nazwy sald i układa 60 świec kolejno przed agregatami."""
    old_single_candle_columns = {
        "saldo_1st_candle",
        "saldo_2nd_candle",
        "saldo_3rd_candle",
        "saldo_4th_candle",
        "saldo_5th_candle",
    }
    single_candle_columns = {
        f"saldo{candle_number}can"
        for candle_number in range(1, 61)
    }
    average_columns = {
        "average_saldo_20_minutes",
        "average_saldo_60_minutes",
    }
    decimal_columns = {
        *old_single_candle_columns,
        "saldo_10aggr_candles",
        "saldo_20_aggr_candles",
        "saldo_60_aggr_candles",
        "100zl_deal",
        "100zl_deal_20",
        "100zl_deal_60",
        "spread",
        "average_spread",
    }
    initial_columns = {
        *decimal_columns,
        "id",
        "signal_id",
        "max_candle",
        "best_candle_20_minute",
        "best_candle_60_datetime",
    }
    migrated_columns = initial_columns - {
        *old_single_candle_columns,
        "max_candle",
        "100zl_deal",
        "spread",
        "best_candle_60_datetime",
    }
    migrated_columns.update(single_candle_columns)
    migrated_columns.add("best_candle_60_minute")
    migrated_columns.add("potential_calculated")
    migrated_columns.update({
        "average_saldo_20_minutes",
        "average_saldo_60_minutes",
    })
    migrated_column_order = [
        "id",
        "signal_id",
        *[f"saldo{index}can" for index in range(1, 6)],
        *sorted(migrated_columns - single_candle_columns - {"id", "signal_id"}),
        *[f"saldo{index}can" for index in range(6, 61)],
    ]
    cursor = Mock()
    cursor.fetchall.side_effect = [
        [
            (
                column,
                "datetime"
                if column == "best_candle_60_datetime"
                else (
                    "decimal(20,5)"
                    if column in decimal_columns
                    else "int"
                ),
            )
            for column in initial_columns
        ],
        [
            (
                column,
                "decimal(20,5)"
                if column in decimal_columns
                or column in single_candle_columns
                or column in average_columns
                else "int",
            )
            for column in migrated_columns
        ],
        [(column, "decimal(20,5)") for column in migrated_column_order],
    ]
    repository = MarketDataRepository.__new__(MarketDataRepository)

    repository._migrate_signal_potention_schema(cursor)

    statements = [call.args[0] for call in cursor.execute.call_args_list]
    for old_name, new_name in zip(
        sorted(old_single_candle_columns),
        [f"saldo{index}can" for index in range(1, 6)],
    ):
        assert any(
            f"CHANGE COLUMN `{old_name}` `{new_name}`" in statement
            for statement in statements
        )
    for old_name, new_name in (
        ("max_candle", "best_candle_20_minute"),
        ("100zl_deal", "100zl_deal_20"),
        ("spread", "average_spread"),
    ):
        assert any(
            f"COALESCE(`{new_name}`, `{old_name}`)" in statement
            for statement in statements
        )
        assert any(
            f"DROP COLUMN `{old_name}`" in statement
            for statement in statements
        )
    assert any(
        "SET best_candle_60_datetime = NULL" in statement
        for statement in statements
    )
    assert any(
        "CHANGE COLUMN best_candle_60_datetime" in statement
        and "best_candle_60_minute INT NULL DEFAULT NULL" in statement
        for statement in statements
    )
    assert any(
        "MODIFY COLUMN `saldo60can`" in statement
        and "AFTER `saldo59can`" in statement
        for statement in statements
    )
    assert any(
        "ADD COLUMN potential_calculated" in statement
        and "DEFAULT FALSE" in statement
        for statement in statements
    )
    assert any(
        "SET potential_calculated = TRUE" in statement
        and "best_candle_60_minute IS NOT NULL" in statement
        for statement in statements
    )
    assert any(
        "ADD COLUMN `average_saldo_20_minutes`" in statement
        for statement in statements
    )
    assert any(
        "ADD COLUMN `average_saldo_60_minutes`" in statement
        for statement in statements
    )
    assert any(
        "SET average_saldo_20_minutes = COALESCE" in statement
        and "WHERE potential_calculated = TRUE" in statement
        for statement in statements
    )
