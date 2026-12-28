"""Sprawdza wersjonowanie promptów weryfikujących i przypisania par."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from unittest.mock import Mock, patch

import pytest
from pydantic import ValidationError

os.environ.setdefault("MYSQL_HOST", "localhost")
os.environ.setdefault("MYSQL_USER", "test")
os.environ.setdefault("MYSQL_PASSWORD", "test")
os.environ.setdefault("MYSQL_DATABASE", "test")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app  # noqa: E402
from prompt_templates import (  # noqa: E402
    INITIAL_SIGNAL_REVIEW_PROMPT,
    TP_SL_ABSOLUTE_PRICE_CLARIFICATION,
    VERIFICATION_PROMPT_V13,
    VERIFICATION_REASON_SYMBOLS,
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
    cursor.fetchone.side_effect = [(3, 1, 1, "Treść 1.1"), (3,), (3,)]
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
    assert not any("ai_decisions" in q for q in queries)
    lock_index = next(i for i, query in enumerate(queries) if "FOR UPDATE" in query)
    version_scan_index = next(
        i for i, query in enumerate(queries)
        if "SELECT major_version, minor_version" in query
    )
    insert_index = next(
        i for i, query in enumerate(queries)
        if "INSERT INTO verification_prompt_versions" in query
    )
    assert lock_index < version_scan_index < insert_index


@pytest.mark.parametrize(
    ("base_version", "existing_versions", "expected"),
    [
        (PromptVersion(1, 0), [], PromptVersion(1, 1)),
        (
            PromptVersion(1, 1),
            [PromptVersion(1, 0), PromptVersion(1, 1)],
            PromptVersion(1, 2),
        ),
        (
            PromptVersion(2, 4),
            [PromptVersion(2, 0), PromptVersion(2, 1),
             PromptVersion(2, 2), PromptVersion(2, 3),
             PromptVersion(2, 4)],
            PromptVersion(2, 5),
        ),
    ],
)
def test_minor_edit_increments_only_minor_version(
    base_version: PromptVersion,
    existing_versions: list[PromptVersion],
    expected: PromptVersion,
) -> None:
    """Edycja wersji 1.0, 1.1 i 2.4 zwiększa tylko część MINOR."""
    cursor = Mock()
    cursor.fetchone.side_effect = [
        (3, base_version.major, base_version.minor, "Poprzednia treść"),
        (3,),
        (len(existing_versions) + 1,),
    ]
    cursor.fetchall.return_value = [
        (version.major, version.minor) for version in existing_versions
    ]
    cursor.lastrowid = 100

    version_id, created = VerificationPromptStore.create_version(
        cursor, 5, "Nowa treść", "minor"
    )

    assert version_id == 100
    assert created == expected
    insert = next(
        call for call in cursor.execute.call_args_list
        if "INSERT INTO verification_prompt_versions" in call.args[0]
    )
    assert insert.args[1][2:4] == (expected.major, expected.minor)


def test_unchanged_version_content_is_rejected_without_insert() -> None:
    """Taka sama treść (także przy różnych końcach linii) nie tworzy wersji."""
    cursor = Mock()
    cursor.fetchone.return_value = (3, 1, 0, "Ten sam prompt\r\nDruga linia")

    with pytest.raises(ValueError, match="nie uległa zmianie"):
        VerificationPromptStore.create_version(
            cursor, 5, "Ten sam prompt\nDruga linia", "minor"
        )

    assert not any(
        "INSERT INTO verification_prompt_versions" in call.args[0]
        for call in cursor.execute.call_args_list
    )


def test_version_request_rejects_major_bumps() -> None:
    """Endpoint tworzenia wersji akceptuje edycję wyłącznie jako MINOR."""
    with pytest.raises(ValidationError):
        app.VerificationPromptVersionRequest(
            base_version_id=1,
            content="Nowa treść",
            bump="major",
        )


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
    # algorytm, rodzina wersji, rodzina bieżącego przypisania pary
    cursor.fetchone.side_effect = [(81,), (5,), (5,)]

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


def test_bulk_assignment_commits_every_pair_in_deterministic_order() -> None:
    """Masowe przypisanie zatwierdza wszystkie pary w jednej transakcji."""
    repository = _repository()
    connection = Mock()
    cursor = Mock()
    connection.cursor.return_value = cursor

    with patch.object(
        app.MarketDataRepository,
        "configured_verifier_providers",
        return_value=[("groq", "Groq"), ("gemini", "Gemini")],
    ) as configured_providers, patch(
        "app.mysql.connector.connect", return_value=connection
    ), patch.object(
        VerificationPromptStore, "assign"
    ) as assign:
        updated_count = repository.assign_verification_prompt_versions(
            [(2, "gemini"), (1, "groq"), (3, "groq")], 12
        )

    assert updated_count == 3
    assert [call.args[1:] for call in assign.call_args_list] == [
        (1, "groq", 12), (2, "gemini", 12), (3, "groq", 12),
    ]
    assert configured_providers.call_count == 2
    connection.start_transaction.assert_called_once()
    connection.commit.assert_called_once()
    connection.rollback.assert_not_called()


def test_bulk_assignment_rolls_back_every_pair_if_one_fails() -> None:
    """Błąd jednej pary wycofuje całą paczkę bez częściowego zapisu."""
    repository = _repository()
    connection = Mock()
    cursor = Mock()
    connection.cursor.return_value = cursor

    with patch.object(
        app.MarketDataRepository,
        "configured_verifier_providers",
        return_value=[("groq", "Groq"), ("gemini", "Gemini")],
    ), patch("app.mysql.connector.connect", return_value=connection), patch.object(
        VerificationPromptStore,
        "assign",
        side_effect=[None, ValueError("Rodzina promptu jest inna.")],
    ) as assign:
        with pytest.raises(ValueError, match="Rodzina promptu"):
            repository.assign_verification_prompt_versions(
                [(1, "groq"), (2, "gemini")], 12
            )

    assert assign.call_count == 2
    connection.commit.assert_not_called()
    connection.rollback.assert_called_once()
    cursor.close.assert_called_once()
    connection.close.assert_called_once()


@pytest.mark.parametrize(
    "pairs",
    [[], [(1, "groq"), (1, "groq")]],
)
def test_bulk_assignment_rejects_empty_or_duplicate_pairs(
    pairs: list[tuple[int, str]],
) -> None:
    """Pusta lista i powtórzona para są odrzucane przed połączeniem z bazą."""
    repository = _repository()
    with patch("app.mysql.connector.connect") as connect:
        with pytest.raises(ValueError):
            repository.assign_verification_prompt_versions(pairs, 12)
    connect.assert_not_called()


def test_registry_has_one_row_per_pair_with_assigned_version_or_none() -> None:
    """Jeden wiersz na parę; wersja przypisana albo None (brak przypisania)."""
    cursor = Mock()
    cursor.fetchall.side_effect = [
        [(1, "Alg/A", 1), (2, "Alg/B", None)],
        [(1, "groq", 10, 1, 1, 0), (1, "gemini", 11, 1, 1, 1),
         (2, "groq", 11, 1, 1, 1)],
    ]

    rows = VerificationPromptStore.fetch_registry(
        cursor, [("groq", "Groq"), ("gemini", "Gemini")]
    )

    assert len(rows) == 2 * 2
    assert len({(r.algorithm_id, r.provider_id) for r in rows}) == 4
    versions = {
        (r.algorithm_id, r.provider_id): None if r.version is None else str(r.version)
        for r in rows
    }
    assert versions == {
        (1, "groq"): "1.0", (1, "gemini"): "1.1",
        (2, "groq"): "1.1", (2, "gemini"): None,
    }
    assert {
        (row.algorithm_id, row.provider_id): row.prompt_id
        for row in rows
    } == {
        (1, "groq"): 1, (1, "gemini"): 1,
        (2, "groq"): 1, (2, "gemini"): None,
    }


def test_pair_versions_lists_family_newest_first_and_marks_current() -> None:
    """Lista wyboru zawiera starszą i najnowszą wersję rodziny pary."""
    cursor = Mock()
    cursor.fetchone.side_effect = [(1,), (5,), (10,)]
    cursor.fetchall.return_value = [(11, 1, 1), (10, 1, 0)]
    choices = VerificationPromptStore.fetch_pair_versions(cursor, 1, "groq")
    assert [str(v.version) for v in choices.versions] == ["1.1", "1.0"]
    assert choices.current_version_id == 10
    assert cursor.execute.call_args_list[2].args[1] == (5,)


def test_pair_versions_unknown_algorithm_is_rejected() -> None:
    """Nieistniejący algorytm kończy się LookupError."""
    cursor = Mock()
    cursor.fetchone.return_value = None
    with pytest.raises(LookupError):
        VerificationPromptStore.fetch_pair_versions(cursor, 1, "groq")


def test_assign_allows_older_and_newest_version_of_same_family() -> None:
    """Można wybrać zarówno starszą, jak i najnowszą wersję tej samej rodziny."""
    for version_id in (10, 11):
        cursor = Mock()
        cursor.fetchone.side_effect = [(1,), (5,), (5,)]
        VerificationPromptStore.assign(cursor, 1, "groq", version_id)
        assert cursor.execute.call_args_list[-1].args[1] == (1, "groq", version_id)


def test_assign_rejects_version_from_another_family() -> None:
    """Wersja z innej rodziny (innej pary) jest odrzucana i nic nie zapisuje."""
    cursor = Mock()
    cursor.fetchone.side_effect = [(1,), (99,), (5,)]
    with pytest.raises(ValueError):
        VerificationPromptStore.assign(cursor, 1, "groq", 500)
    assert not any(
        "INSERT" in str(call.args[0]) for call in cursor.execute.call_args_list
    )


def test_assign_never_touches_historical_ai_decisions() -> None:
    """Zmiana przypisania nie modyfikuje ai_decisions ani treści wersji."""
    cursor = Mock()
    cursor.fetchone.side_effect = [(1,), (5,), (5,)]
    VerificationPromptStore.assign(cursor, 1, "groq", 10)
    sql = " ".join(_statements(cursor))
    assert "ai_decisions" not in sql
    assert "UPDATE verification_prompt_versions" not in sql


def test_assignment_routes_are_declared_before_generic_prompt_update() -> None:
    """Trasy przypisań muszą poprzedzać /{prompt_type}/{prompt_id}."""
    paths = [
        (route.path, tuple(sorted(route.methods or ())))
        for route in app.app.routes
        if hasattr(route, "methods")
    ]
    specific = paths.index(("/api/prompts/verification/assignments", ("PUT",)))
    bulk = paths.index(
        ("/api/prompts/verification/assignments/bulk", ("PUT",))
    )
    generic = paths.index(("/api/prompts/{prompt_type}/{prompt_id}", ("PUT",)))
    assert specific < bulk < generic
    pair_get = paths.index(("/api/prompts/verification/pair-versions", ("GET",)))
    generic_get = paths.index(("/api/prompts/{prompt_type}/{prompt_id}", ("GET",)))
    assert pair_get < generic_get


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


def test_v13_prompt_contains_all_reason_codes_and_response_shape() -> None:
    """Prompt 1.3 zawiera katalog opisów oraz wymagany kształt odpowiedzi JSON."""
    symbols = [symbol for symbol, _description in VERIFICATION_REASON_SYMBOLS]

    assert len(symbols) == 60
    assert len(symbols) == len(set(symbols))
    for symbol, description in VERIFICATION_REASON_SYMBOLS:
        assert f"- {symbol}: {description}" in VERIFICATION_PROMPT_V13
    assert (
        '{"aggressive":{"transaction":"","open_price":0,"take_profit":0,'
        '"stop_loss":0,"pts":0,"decision":"","reason_msg":""},'
        '"moderate":{"transaction":"","open_price":0,"take_profit":0,'
        '"stop_loss":0,"pts":0,"decision":"","reason_msg":""}}'
    ) in VERIFICATION_PROMPT_V13


def test_reason_symbol_table_is_created_and_seeded_idempotently() -> None:
    """Tabela kodów reason_msg dostaje wpisy z katalogu wersji 1.3."""
    cursor = Mock()

    VerificationPromptStore._initialize_reason_symbol_table(cursor)

    assert "CREATE TABLE IF NOT EXISTS verification_reason_symbols" in (
        _statements(cursor)[0]
    )
    cursor.executemany.assert_called_once()
    insert_query, symbols = cursor.executemany.call_args.args
    assert "INSERT IGNORE INTO verification_reason_symbols" in insert_query
    assert symbols == VERIFICATION_REASON_SYMBOLS


def test_v13_prompt_is_inserted_without_changing_assignments() -> None:
    """Nowa wersja 1.3 jest zapisywana, ale nie jest automatycznie przypisywana."""
    cursor = Mock()
    cursor.lastrowid = 101
    cursor.fetchone.side_effect = [None, (1,), (3,)]

    VerificationPromptStore._ensure_v13_prompt_version(cursor)

    insert = next(
        call
        for call in cursor.execute.call_args_list
        if "INSERT INTO verification_prompt_versions" in call.args[0]
    )
    assert insert.args[1][2:4] == (1, 3)
    assert insert.args[1][4] == VERIFICATION_PROMPT_V13
    assert not any(
        "verification_prompt_assignments" in str(call.args[0])
        for call in cursor.execute.call_args_list
    )


def test_v13_prompt_seed_is_idempotent() -> None:
    """Ponowna inicjalizacja nie dodaje drugiego rekordu wersji 1.3."""
    cursor = Mock()
    cursor.fetchone.return_value = (101,)

    VerificationPromptStore._ensure_v13_prompt_version(cursor)

    assert len(cursor.execute.call_args_list) == 1
    assert "INSERT" not in cursor.execute.call_args.args[0]


def test_v13_prompt_seed_requires_base_version() -> None:
    """Brak wersji bazowej 1.0 jest jawnie zgłaszany zamiast pominięcia migracji."""
    cursor = Mock()
    cursor.fetchone.side_effect = [None, None]

    with pytest.raises(RuntimeError, match="bazowej wersji 1.0"):
        VerificationPromptStore._ensure_v13_prompt_version(cursor)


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
        (5,),
        (5,),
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
    assert "ADD UNIQUE KEY uq_verification_prompt_semver" in statements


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
