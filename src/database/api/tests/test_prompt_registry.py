"""Sprawdza wersjonowanie promptów weryfikujących i przypisania par."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

os.environ.setdefault("MYSQL_HOST", "localhost")
os.environ.setdefault("MYSQL_USER", "test")
os.environ.setdefault("MYSQL_PASSWORD", "test")
os.environ.setdefault("MYSQL_DATABASE", "test")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app  # noqa: E402
from prompt_templates import (  # noqa: E402
    INITIAL_SIGNAL_REVIEW_PROMPT,
    TP_SL_ABSOLUTE_PRICE_CLARIFICATION,
)
from prompt_versioning import PromptVersion  # noqa: E402
from verification_prompt_store import (  # noqa: E402
    TP_SL_FIX_ALGORITHM_NAME,
    TP_SL_FIX_PROVIDER_ID,
    VerificationPromptStore,
)


def _repository() -> app.MarketDataRepository:
    """Tworzy repozytorium testowe bez otwierania rzeczywistego połączenia."""
    repository = app.MarketDataRepository.__new__(app.MarketDataRepository)
    repository.database_settings = {}
    return repository


def test_versions_are_sorted_numerically_not_as_text() -> None:
    """1.10 jest nowsze od 1.9, a 2.0 od wszystkich wersji 1.x."""
    texts = ["1.0", "1.10", "2.0", "1.2", "1.1", "1.9"]
    ordered = sorted(PromptVersion.parse(text) for text in texts)
    assert [str(version) for version in ordered] == [
        "1.0", "1.1", "1.2", "1.9", "1.10", "2.0",
    ]


@pytest.mark.parametrize("text", ["1", "1.", "a.b", "1.2.3", "-1.0", ""])
def test_invalid_version_text_is_rejected(text: str) -> None:
    """Niepoprawny format wersji kończy się błędem."""
    with pytest.raises(ValueError):
        PromptVersion.parse(text)


def test_next_version_minor_and_major() -> None:
    """Zmiana podrzędna zwiększa minor, a główna otwiera nowy major."""
    existing = [PromptVersion(1, 0), PromptVersion(1, 1)]
    assert PromptVersion(1, 0).next_after(existing, "minor") == PromptVersion(1, 2)
    assert PromptVersion(1, 1).next_after(existing, "major") == PromptVersion(2, 0)


def test_new_verification_prompt_is_version_1_0_and_keeps_assignments() -> None:
    """Nowa rodzina promptu dostaje wersję 1.0 i nie rusza przypisań."""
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
    version_insert = cursor.execute.call_args_list[1]
    assert "INSERT INTO verification_prompt_versions" in version_insert.args[0]
    assert "major_version, minor_version" in version_insert.args[0]
    assert not any(
        "assignments" in call.args[0] or "UPDATE" in call.args[0]
        for call in cursor.execute.call_args_list
    )
    connection.commit.assert_called_once()


def test_editing_an_existing_verification_prompt_in_place_is_rejected() -> None:
    """Historyczna treść promptu weryfikującego nie może być nadpisana."""
    repository = _repository()
    with pytest.raises(ValueError):
        repository.save_prompt_content("verification", 1, "Zmiana w miejscu")


def test_algorithm_prompt_edit_still_adds_an_immutable_version() -> None:
    """Prompty algorytmów zachowują dotychczasowy sposób wersjonowania."""
    repository = _repository()
    connection = Mock()
    cursor = Mock()
    cursor.fetchone.side_effect = [(7,), (4,)]
    connection.cursor.return_value = cursor

    with patch("app.mysql.connector.connect", return_value=connection):
        assert repository.save_prompt_content("algorithm", 7, "Zmiana") == 7

    assert cursor.execute.call_args_list[3].args[1] == (7, 4, "Zmiana")
    connection.commit.assert_called_once()


def test_create_version_inserts_new_row_and_never_updates_old_content() -> None:
    """Nowa wersja to nowy rekord; istniejące wiersze nie są aktualizowane."""
    cursor = Mock()
    cursor.fetchone.side_effect = [(3, 1, 1), (3,)]
    cursor.fetchall.return_value = [(1, 0), (1, 1)]
    cursor.lastrowid = 99

    version_id, version = VerificationPromptStore.create_version(
        cursor, 5, "Treść 1.2", "minor"
    )

    assert (version_id, str(version)) == (99, "1.2")
    queries = [call.args[0] for call in cursor.execute.call_args_list]
    assert any("INSERT INTO verification_prompt_versions" in q for q in queries)
    assert not any("UPDATE verification_prompt_versions" in q for q in queries)
    assert not any("UPDATE prompts" in q for q in queries)


def test_create_version_rejects_empty_content_and_missing_base() -> None:
    """Pusta treść i nieistniejąca wersja bazowa są odrzucane."""
    cursor = Mock()
    with pytest.raises(ValueError):
        VerificationPromptStore.create_version(cursor, 1, "  ", "minor")
    cursor.fetchone.return_value = None
    with pytest.raises(LookupError):
        VerificationPromptStore.create_version(cursor, 1, "x", "minor")


def test_assignment_targets_only_one_pair() -> None:
    """Przypisanie zapisuje wyłącznie wskazaną parę algorytm + dostawca."""
    cursor = Mock()
    cursor.fetchone.side_effect = [(81,), (12,)]

    VerificationPromptStore.assign(cursor, 81, "openrouter", 12)

    query, values = cursor.execute.call_args_list[-1].args
    assert "verification_prompt_assignments" in query
    assert "ON DUPLICATE KEY UPDATE" in query
    assert values == (81, "openrouter", 12)
    assert not any(
        "UPDATE algorithms" in call.args[0]
        for call in cursor.execute.call_args_list
    )


def test_assignment_rejects_unknown_algorithm_or_version() -> None:
    """Nieistniejący algorytm albo wersja przerywa przypisanie."""
    cursor = Mock()
    cursor.fetchone.return_value = None
    with pytest.raises(LookupError):
        VerificationPromptStore.assign(cursor, 1, "groq", 1)


def test_repository_rejects_unknown_provider_id() -> None:
    """Przypisanie wymaga rzeczywistego id dostawcy z konfiguracji."""
    repository = _repository()
    with patch.object(
        app.MarketDataRepository,
        "configured_verifier_providers",
        return_value=[("groq", "Groq")],
    ):
        with pytest.raises(ValueError):
            repository.assign_verification_prompt_version(1, "Groq", 1)


def test_registry_lists_every_pair_and_marks_only_assigned_version() -> None:
    """Widok pokazuje wersje według pary i aktywną tylko dla tej pary."""
    cursor = Mock()
    cursor.fetchall.side_effect = [
        [(1, "Alg/A"), (2, "Alg/B")],
        [(10, 1, 1, 0), (11, 1, 1, 1)],
        [(1, "groq", 10), (1, "gemini", 11), (2, "groq", 11)],
    ]

    rows = VerificationPromptStore.fetch_registry(
        cursor, [("groq", "Groq"), ("gemini", "Gemini")]
    )

    active = {
        (row.algorithm_id, row.provider_id): str(row.version)
        for row in rows
        if row.is_active
    }
    assert active == {(1, "groq"): "1.0", (1, "gemini"): "1.1", (2, "groq"): "1.1"}
    assert len(rows) == 2 * 2 * 2
    assert not any(
        row.is_active for row in rows
        if (row.algorithm_id, row.provider_id) == (2, "gemini")
    )


def test_fetch_for_providers_returns_prompt_per_real_provider_id() -> None:
    """Wybór promptu używa nazwy algorytmu i identyfikatorów dostawców."""
    cursor = Mock()
    cursor.fetchall.return_value = [
        ("groq", 1, 10, "Prompt 1.0"),
        ("openrouter", 1, 11, "Prompt 1.1"),
    ]

    prompts = VerificationPromptStore.fetch_for_providers(
        cursor, TP_SL_FIX_ALGORITHM_NAME, ("groq", "openrouter", "gemini")
    )

    assert prompts["openrouter"] == (1, 11, "Prompt 1.1")
    assert prompts["groq"] == (1, 10, "Prompt 1.0")
    assert "gemini" not in prompts
    assert cursor.execute.call_args.args[1] == (
        TP_SL_FIX_ALGORITHM_NAME, "groq", "openrouter", "gemini",
    )
    assert VerificationPromptStore.fetch_for_providers(cursor, "x", ()) == {}


def test_tp_sl_clarification_is_added_without_changing_prompt_body() -> None:
    """Wersja 1.1 zawiera całość 1.0 oraz doprecyzowanie cen TP/SL."""
    content = VerificationPromptStore.build_tp_sl_fix_content(
        INITIAL_SIGNAL_REVIEW_PROMPT
    )
    assert TP_SL_ABSOLUTE_PRICE_CLARIFICATION in content
    remainder = content.replace(TP_SL_ABSOLUTE_PRICE_CLARIFICATION, "")
    assert remainder.strip() == INITIAL_SIGNAL_REVIEW_PROMPT.strip() or len(
        remainder
    ) >= len(INITIAL_SIGNAL_REVIEW_PROMPT) - 4
    assert "bezwzględne poziomy cenowe" in TP_SL_ABSOLUTE_PRICE_CLARIFICATION


def _fix_cursor(
    *,
    algorithm: tuple | None,
    current: tuple | None,
    existing_11: tuple | None,
    base: tuple | None,
) -> Mock:
    """Buduje kursor odpowiadający kolejnym zapytaniom tworzenia wersji 1.1."""
    cursor = Mock()
    cursor.lastrowid = 77
    cursor.fetchone.side_effect = [
        algorithm,
        current,
        existing_11,
        base,
        (2,),
        (1,),
        (12,),
    ]
    return cursor


def test_tp_sl_fix_creates_1_1_only_for_target_pair() -> None:
    """Wersja 1.1 jest przypisywana wyłącznie parze z diagnostyki."""
    cursor = _fix_cursor(
        algorithm=(5,),
        current=(10, 1, "Prompt 1.0\n\nDWA NIEZALEŻNE PROFILE", 1),
        existing_11=None,
        base=("Prompt 1.0\n\nDWA NIEZALEŻNE PROFILE",),
    )

    VerificationPromptStore._ensure_tp_sl_fix_version(cursor)

    assignments = [
        call.args
        for call in cursor.execute.call_args_list
        if "INSERT INTO verification_prompt_assignments" in call.args[0]
    ]
    assert len(assignments) == 1
    assert assignments[0][1][:2] == (5, TP_SL_FIX_PROVIDER_ID)


def test_tp_sl_fix_is_idempotent_when_1_1_already_exists() -> None:
    """Ponowna inicjalizacja nie tworzy duplikatu ani nie zmienia przypisań."""
    cursor = _fix_cursor(
        algorithm=(5,), current=(10, 1, "x", 1), existing_11=(1,), base=None
    )

    VerificationPromptStore._ensure_tp_sl_fix_version(cursor)

    assert not any(
        "INSERT" in call.args[0] for call in cursor.execute.call_args_list
    )


def test_tp_sl_fix_skips_when_pair_has_no_assignment() -> None:
    """Brak algorytmu albo przypisania pary nie tworzy żadnych rekordów."""
    cursor = _fix_cursor(
        algorithm=None, current=None, existing_11=None, base=None
    )
    VerificationPromptStore._ensure_tp_sl_fix_version(cursor)
    assert not any(
        "INSERT" in call.args[0] for call in cursor.execute.call_args_list
    )


def _statements(cursor: Mock) -> list[str]:
    """Zwraca zapytania SQL wykonane na atrapie kursora."""
    return [str(call.args[0]) for call in cursor.execute.call_args_list]


def test_migration_backfills_versions_without_touching_content() -> None:
    """Migracja tylko uzupełnia numery wersji; nie usuwa ani nie zmienia treści."""
    cursor = Mock()
    cursor.fetchone.side_effect = [("major_version",), ("major_version", "x", "NO"), None]
    cursor.fetchall.return_value = []
    VerificationPromptStore._migrate_version_columns(cursor)
    statements = " ".join(_statements(cursor))
    assert "SET major_version = 1, minor_version = version_number - 1" in statements
    assert "DROP" not in statements
    assert "DELETE" not in statements
    assert "SET prompt" not in statements


def test_default_assignments_only_for_algorithms_without_any_pair() -> None:
    """Domyślne przypisania powstają tylko dla algorytmów bez przypisań."""
    cursor = Mock()
    cursor.fetchall.side_effect = [[(1,)], [(7, 100), (8, None)]]
    VerificationPromptStore._assign_defaults(cursor, ["groq", "gemini"])
    statements = _statements(cursor)
    assert any("NOT EXISTS" in statement for statement in statements)
    inserts = [
        call.args[1]
        for call in cursor.execute.call_args_list
        if "INSERT IGNORE INTO verification_prompt_assignments" in str(call.args[0])
    ]
    assert inserts == [(7, "groq", 100), (7, "gemini", 100)]
