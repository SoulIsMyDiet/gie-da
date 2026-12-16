"""Sprawdza rejestry promptów i ich trwałe przypisania."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("MYSQL_HOST", "localhost")
os.environ.setdefault("MYSQL_USER", "test")
os.environ.setdefault("MYSQL_PASSWORD", "test")
os.environ.setdefault("MYSQL_DATABASE", "test")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app  # noqa: E402


def _repository() -> app.MarketDataRepository:
    """Tworzy repozytorium testowe bez otwierania rzeczywistego połączenia."""
    repository = app.MarketDataRepository.__new__(app.MarketDataRepository)
    repository.database_settings = {}
    return repository


def test_registry_uses_algorithm_prompt_table_and_verification_assignment() -> None:
    """Oba widoki korzystają z jednej listy algorytmów i osobnych promptów."""
    repository = _repository()
    connection = Mock()
    cursor = Mock()
    connection.cursor.return_value = cursor
    cursor.fetchall.side_effect = [
        [(8, "AI/BTCUSD", "Provider", "BTC/USD", "AI", 3)],
        [(1,), (3,)],
    ]

    with patch("app.mysql.connector.connect", return_value=connection):
        algorithms, prompt_ids = repository.fetch_prompt_registry("algorithm")

    assert algorithms[0][0:2] == (8, "AI/BTCUSD")
    assert prompt_ids == [1, 3]
    assert "algorithm.prompt_id" in cursor.execute.call_args_list[0].args[0]
    assert "FROM algorithm_prompts" in cursor.execute.call_args_list[1].args[0]

    cursor.fetchall.side_effect = [
        [(8, "AI/BTCUSD", "Provider", "BTC/USD", "AI", 2)],
        [(1,), (2,)],
    ]
    with patch("app.mysql.connector.connect", return_value=connection):
        algorithms, prompt_ids = repository.fetch_prompt_registry("verification")

    assert algorithms[0][5] == 2
    assert prompt_ids == [1, 2]
    assert (
        "algorithm.verification_prompt_id"
        in cursor.execute.call_args_list[2].args[0]
    )
    assert "FROM prompts" in cursor.execute.call_args_list[3].args[0]


def test_new_prompt_creation_does_not_change_algorithm_assignments() -> None:
    """Tworzy prompt i wersję pierwszą bez aktualizowania algorytmów."""
    repository = _repository()
    connection = Mock()
    cursor = Mock()
    cursor.lastrowid = 24
    connection.cursor.return_value = cursor

    with patch("app.mysql.connector.connect", return_value=connection):
        prompt_id = repository.save_prompt_content(
            "verification", None, "Nowa treść promptu"
        )

    assert prompt_id == 24
    assert cursor.execute.call_args_list[0].args[0].lstrip().startswith(
        "INSERT INTO prompts"
    )
    assert "prompt_in_use" in cursor.execute.call_args_list[0].args[0]
    assert "INSERT INTO verification_prompt_versions" in (
        cursor.execute.call_args_list[1].args[0]
    )
    assert not any(
        "UPDATE algorithms" in call.args[0]
        for call in cursor.execute.call_args_list
    )
    connection.commit.assert_called_once()


def test_prompt_edit_adds_an_immutable_version() -> None:
    """Edycja promptu zwiększa numer wersji i zapisuje pełną nową treść."""
    repository = _repository()
    connection = Mock()
    cursor = Mock()
    cursor.fetchone.side_effect = [(7,), (4,)]
    connection.cursor.return_value = cursor

    with patch("app.mysql.connector.connect", return_value=connection):
        prompt_id = repository.save_prompt_content(
            "algorithm", 7, "Zmieniony prompt"
        )

    assert prompt_id == 7
    assert cursor.execute.call_args_list[0].args[1] == (7,)
    assert cursor.execute.call_args_list[1].args[1] == (7,)
    assert cursor.execute.call_args_list[2].args[1] == ("Zmieniony prompt", 7)
    assert cursor.execute.call_args_list[3].args[1] == (
        7,
        4,
        "Zmieniony prompt",
    )
    connection.commit.assert_called_once()


def test_assignment_targets_only_one_algorithm_and_commits_atomically() -> None:
    """Zmiana przypisania jest ograniczona ID algorytmu i transakcyjna."""
    repository = _repository()
    connection = Mock()
    cursor = Mock()
    cursor.fetchone.side_effect = [(2,), (81,)]
    connection.cursor.return_value = cursor

    with patch("app.mysql.connector.connect", return_value=connection):
        repository.assign_verification_prompt(81, 2)

    update_query, update_values = cursor.execute.call_args_list[2].args
    assert "UPDATE algorithms" in update_query
    assert "WHERE id = %s" in update_query
    assert update_values == (2, 81)
    connection.start_transaction.assert_called_once()
    connection.commit.assert_called_once()
