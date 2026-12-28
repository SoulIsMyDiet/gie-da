"""Wersjonowane prompty weryfikujące przypisywane do pary algorytm + dostawca AI."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Iterable, Sequence

from prompt_templates import (
    TP_SL_ABSOLUTE_PRICE_CLARIFICATION,
    VERIFICATION_PROMPT_V13,
    VERIFICATION_REASON_SYMBOLS,
)
from prompt_versioning import PromptVersion, VersionBump

LOGGER = logging.getLogger("gieda.verification_prompts")

# Backend: para, dla której utworzono wersję 1.1 po diagnostyce historii decyzji.
TP_SL_FIX_ALGORITHM_NAME = "Grok-45/USDMXNStrategyV1"
TP_SL_FIX_PROVIDER_ID = "openrouter"
TP_SL_FIX_VERSION = PromptVersion(1, 1)
PROMPT_V13_FAMILY_ID = 1
PROMPT_V13_VERSION = PromptVersion(1, 3)
_PARAMETERS_SECTION_END = "nie z arbitralnych wartości."
_PROFILES_SECTION_HEADER = "\n\nDWA NIEZALEŻNE PROFILE"


@dataclass(frozen=True)
class PromptVersionRecord:
    """Opisuje jedną niezmienną wersję promptu weryfikującego."""

    version_id: int
    prompt_id: int
    version: PromptVersion


@dataclass(frozen=True)
class PromptAssignmentRow:
    """Opisuje jeden wiersz widoku: para algorytm + dostawca i jej wersja.

    Pola wersji są puste (None), gdy para nie ma przypisania. Wtedy prompt_id
    wskazuje domyślną rodzinę algorytmu, jeśli jest dostępna.
    """

    algorithm_id: int
    algorithm_name: str
    provider_id: str
    provider_label: str
    version_id: int | None
    prompt_id: int | None
    version: PromptVersion | None


@dataclass(frozen=True)
class PairVersionChoices:
    """Wersje dostępne dla jednej pary oraz aktualnie przypisana wersja."""

    current_version_id: int | None
    versions: list[PromptVersionRecord]


class VerificationPromptStore:
    """Zarządza wersjami promptów i ich przypisaniami do par algorytm + AI.

    Klasa nie otwiera połączeń; każda metoda dostaje kursor, dzięki czemu
    wywołujący decyduje o granicach transakcji.
    """

    @staticmethod
    def initialize_schema(
        cursor: Any, provider_ids: Sequence[str]
    ) -> None:
        """Tworzy kolumny wersji, tabelę przypisań i domyślne przypisania.

        Operacja jest idempotentna i niczego nie usuwa ani nie nadpisuje.

        Args:
            cursor: Kursor aktywnego połączenia MySQL.
            provider_ids: Identyfikatory dostawców z konfiguracji weryfikatora.

        Raises:
            mysql.connector.Error: Gdy migracja schematu się nie powiedzie.
        """
        VerificationPromptStore._migrate_version_columns(cursor)
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS verification_prompt_assignments (
                id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
                algorithm_id BIGINT UNSIGNED NOT NULL,
                provider_id VARCHAR(64) CHARACTER SET ascii
                    COLLATE ascii_bin NOT NULL,
                prompt_version_id BIGINT UNSIGNED NOT NULL,
                assigned_at_utc DATETIME(6) NOT NULL
                    DEFAULT CURRENT_TIMESTAMP(6),
                UNIQUE KEY uq_verification_prompt_pair
                    (algorithm_id, provider_id),
                INDEX idx_verification_prompt_assignment_version
                    (prompt_version_id),
                CONSTRAINT fk_verification_assignment_algorithm
                    FOREIGN KEY (algorithm_id) REFERENCES algorithms(id)
                    ON DELETE RESTRICT,
                CONSTRAINT fk_verification_assignment_version
                    FOREIGN KEY (prompt_version_id)
                    REFERENCES verification_prompt_versions(id)
                    ON DELETE RESTRICT
            ) ENGINE=InnoDB
            DEFAULT CHARACTER SET utf8mb4
            COLLATE utf8mb4_unicode_ci
            """
        )
        VerificationPromptStore._assign_defaults(cursor, provider_ids)
        VerificationPromptStore._ensure_tp_sl_fix_version(cursor)
        VerificationPromptStore._initialize_reason_symbol_table(cursor)
        VerificationPromptStore._ensure_v13_prompt_version(cursor)

    @staticmethod
    def _initialize_reason_symbol_table(cursor: Any) -> None:
        """Tworzy katalog kodów reason_msg i uzupełnia brakujące pozycje.

        Args:
            cursor: Kursor aktywnego połączenia MySQL.

        Raises:
            mysql.connector.Error: Gdy utworzenie tabeli lub zapis kodów się nie powiedzie.
        """
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS verification_reason_symbols (
                symbol VARCHAR(8) CHARACTER SET ascii COLLATE ascii_bin
                    NOT NULL PRIMARY KEY,
                explanation VARCHAR(255) NOT NULL
            ) ENGINE=InnoDB
            DEFAULT CHARACTER SET utf8mb4
            COLLATE utf8mb4_unicode_ci
            """
        )
        cursor.executemany(
            """
            INSERT IGNORE INTO verification_reason_symbols
                (symbol, explanation)
            VALUES (%s, %s)
            """,
            VERIFICATION_REASON_SYMBOLS,
        )

    @staticmethod
    def _ensure_v13_prompt_version(cursor: Any) -> None:
        """Dodaje pełny prompt 1.3 do bazowej rodziny bez zmiany przypisań.

        Wersja powstaje tylko raz. Istniejące wersje i przypisania pozostają
        niezmienione, a powtórne uruchomienie nie tworzy duplikatu.

        Args:
            cursor: Kursor aktywnego połączenia MySQL.

        Raises:
            RuntimeError: Gdy bazowa wersja promptu 1.0 nie istnieje.
            mysql.connector.Error: Gdy odczyt lub zapis wersji się nie powiedzie.
        """
        cursor.execute(
            """
            SELECT id FROM verification_prompt_versions
            WHERE prompt_id = %s AND major_version = %s AND minor_version = %s
            """,
            (
                PROMPT_V13_FAMILY_ID,
                PROMPT_V13_VERSION.major,
                PROMPT_V13_VERSION.minor,
            ),
        )
        if cursor.fetchone() is not None:
            return

        cursor.execute(
            """
            SELECT id FROM verification_prompt_versions
            WHERE prompt_id = %s AND major_version = 1 AND minor_version = 0
            """,
            (PROMPT_V13_FAMILY_ID,),
        )
        if cursor.fetchone() is None:
            raise RuntimeError(
                "Nie znaleziono bazowej wersji 1.0 promptu do utworzenia wersji 1.3."
            )

        VerificationPromptStore._insert_version(
            cursor,
            PROMPT_V13_FAMILY_ID,
            PROMPT_V13_VERSION,
            VERIFICATION_PROMPT_V13,
        )
        LOGGER.info(
            "Utworzono prompt %s w bazowej rodzinie %s bez zmiany przypisań.",
            PROMPT_V13_VERSION,
            PROMPT_V13_FAMILY_ID,
        )

    @staticmethod
    def _migrate_version_columns(cursor: Any) -> None:
        """Dodaje numer główny i podrzędny; istniejące wersje stają się 1.x.

        Pierwsza istniejąca wersja (version_number=1) staje się 1.0, kolejne
        1.1, 1.2... W ten sposób żadna treść ani ID wersji się nie zmienia.
        """
        cursor.execute(
            "SHOW COLUMNS FROM verification_prompt_versions LIKE %s",
            ("major_version",),
        )
        if cursor.fetchone() is None:
            cursor.execute(
                """
                ALTER TABLE verification_prompt_versions
                ADD COLUMN major_version SMALLINT UNSIGNED NULL
                    AFTER version_number,
                ADD COLUMN minor_version SMALLINT UNSIGNED NULL
                    AFTER major_version
                """
            )
        cursor.execute(
            """
            UPDATE verification_prompt_versions
            SET major_version = 1, minor_version = version_number - 1
            WHERE major_version IS NULL OR minor_version IS NULL
            """
        )
        cursor.execute(
            "SHOW COLUMNS FROM verification_prompt_versions LIKE %s",
            ("major_version",),
        )
        column = cursor.fetchone()
        if column is not None and str(column[2]).upper() == "YES":
            cursor.execute(
                """
                ALTER TABLE verification_prompt_versions
                MODIFY COLUMN major_version SMALLINT UNSIGNED NOT NULL,
                MODIFY COLUMN minor_version SMALLINT UNSIGNED NOT NULL
                """
            )
        cursor.execute(
            "SHOW INDEX FROM verification_prompt_versions WHERE Key_name = %s",
            ("uq_verification_prompt_semver",),
        )
        if not cursor.fetchall():
            cursor.execute(
                """
                ALTER TABLE verification_prompt_versions
                ADD UNIQUE KEY uq_verification_prompt_semver
                    (prompt_id, major_version, minor_version)
                """
            )

    @staticmethod
    def _assign_defaults(cursor: Any, provider_ids: Sequence[str]) -> None:
        """Nadaje bazową wersję algorytmom AI bez dotychczasowych przypisań.

        Dotyczy algorytmów pochodzących z migracji oraz nowo zarejestrowanych.
        Algorytmy z wyłączoną flagą ai_verification_enabled są pomijane.
        Bazą jest najstarsza wersja promptu dotychczas przypisanego do
        algorytmu (albo jedynego aktywnego promptu). Algorytmy, które mają już
        jakiekolwiek przypisanie, nie są ruszane, więc nowy dostawca musi
        dostać przypisanie jawnie.
        """
        if not provider_ids:
            return
        cursor.execute(
            "SELECT id FROM prompts WHERE prompt_in_use = TRUE ORDER BY id LIMIT 2"
        )
        active = cursor.fetchall()
        active_prompt_id = int(active[0][0]) if len(active) == 1 else None
        cursor.execute(
            """
            SELECT algorithm.id,
                   (SELECT version.id
                    FROM verification_prompt_versions AS version
                    WHERE version.prompt_id =
                          COALESCE(algorithm.verification_prompt_id, %s)
                    ORDER BY version.major_version, version.minor_version
                    LIMIT 1)
            FROM algorithms AS algorithm
            WHERE algorithm.ai_verification_enabled = TRUE
                AND NOT EXISTS (
                    SELECT 1
                    FROM verification_prompt_assignments AS assignment
                    WHERE assignment.algorithm_id = algorithm.id
                )
            """,
            (active_prompt_id,),
        )
        for algorithm_id, version_id in cursor.fetchall():
            if version_id is None:
                continue
            for provider_id in provider_ids:
                cursor.execute(
                    """
                    INSERT IGNORE INTO verification_prompt_assignments
                        (algorithm_id, provider_id, prompt_version_id)
                    VALUES (%s, %s, %s)
                    """,
                    (int(algorithm_id), provider_id, int(version_id)),
                )

    @staticmethod
    def build_tp_sl_fix_content(base_content: str) -> str:
        """Dopisuje doprecyzowanie TP/SL do treści wersji 1.0.

        Args:
            base_content: Pełna treść promptu 1.0.

        Returns:
            Treść 1.0 z dodatkowym akapitem w sekcji PARAMETRY.

        Raises:
            ValueError: Gdy w treści nie ma sekcji PARAMETRY ani PROFILI.
        """
        clarification = TP_SL_ABSOLUTE_PRICE_CLARIFICATION.strip()
        if _PARAMETERS_SECTION_END in base_content:
            return base_content.replace(
                _PARAMETERS_SECTION_END,
                _PARAMETERS_SECTION_END + "\n" + clarification,
                1,
            )
        if _PROFILES_SECTION_HEADER in base_content:
            return base_content.replace(
                _PROFILES_SECTION_HEADER,
                "\n" + clarification + _PROFILES_SECTION_HEADER,
                1,
            )
        raise ValueError("Nie znaleziono miejsca na doprecyzowanie TP/SL.")

    @staticmethod
    def _ensure_tp_sl_fix_version(cursor: Any) -> None:
        """Tworzy wersję 1.1 i przypisuje ją wyłącznie wskazanej parze.

        Wersja powstaje jednorazowo z treści 1.0; jeżeli 1.1 już istnieje,
        nic się nie zmienia, więc późniejsze decyzje użytkownika o
        przypisaniu nie są nadpisywane.
        """
        cursor.execute(
            "SELECT id FROM algorithms WHERE name = %s",
            (TP_SL_FIX_ALGORITHM_NAME,),
        )
        algorithm = cursor.fetchone()
        if algorithm is None:
            return
        cursor.execute(
            """
            SELECT assignment.prompt_version_id, version.prompt_id,
                   version.prompt, version.major_version
            FROM verification_prompt_assignments AS assignment
            JOIN verification_prompt_versions AS version
                ON version.id = assignment.prompt_version_id
            WHERE assignment.algorithm_id = %s AND assignment.provider_id = %s
            """,
            (int(algorithm[0]), TP_SL_FIX_PROVIDER_ID),
        )
        current = cursor.fetchone()
        if current is None:
            return
        prompt_id = int(current[1])
        cursor.execute(
            """
            SELECT 1 FROM verification_prompt_versions
            WHERE prompt_id = %s AND major_version = %s AND minor_version = %s
            """,
            (prompt_id, TP_SL_FIX_VERSION.major, TP_SL_FIX_VERSION.minor),
        )
        if cursor.fetchone() is not None:
            return
        cursor.execute(
            """
            SELECT prompt FROM verification_prompt_versions
            WHERE prompt_id = %s AND major_version = 1 AND minor_version = 0
            """,
            (prompt_id,),
        )
        base = cursor.fetchone()
        if base is None:
            return
        new_version_id = VerificationPromptStore._insert_version(
            cursor,
            prompt_id,
            TP_SL_FIX_VERSION,
            VerificationPromptStore.build_tp_sl_fix_content(str(base[0])),
        )
        VerificationPromptStore.assign(
            cursor,
            int(algorithm[0]),
            TP_SL_FIX_PROVIDER_ID,
            new_version_id,
        )
        LOGGER.info(
            "Utworzono prompt %s dla pary %s + %s.",
            TP_SL_FIX_VERSION,
            TP_SL_FIX_ALGORITHM_NAME,
            TP_SL_FIX_PROVIDER_ID,
        )

    @staticmethod
    def _insert_version(
        cursor: Any, prompt_id: int, version: PromptVersion, content: str
    ) -> int:
        """Dodaje nowy rekord wersji; istniejących rekordów nigdy nie zmienia.

        Returns:
            ID nowego rekordu wersji.
        """
        cursor.execute(
            """
            SELECT COALESCE(MAX(version_number), 0) + 1
            FROM verification_prompt_versions WHERE prompt_id = %s
            """,
            (prompt_id,),
        )
        version_number = int(cursor.fetchone()[0])
        cursor.execute(
            """
            INSERT INTO verification_prompt_versions
                (prompt_id, version_number, major_version, minor_version,
                 prompt)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (prompt_id, version_number, version.major, version.minor, content),
        )
        return int(cursor.lastrowid)

    @staticmethod
    def create_version(
        cursor: Any, base_version_id: int, content: str, bump: VersionBump
    ) -> tuple[int, PromptVersion]:
        """Tworzy nową wersję na bazie istniejącej, bez zmiany starych treści.

        Args:
            cursor: Kursor w otwartej transakcji.
            base_version_id: Wersja, od której liczony jest nowy numer.
            content: Pełna treść nowej wersji.
            bump: "minor" (np. 1.1 -> 1.2) albo "major" (np. 1.2 -> 2.0).

        Returns:
            ID nowego rekordu i jego numer wersji.

        Raises:
            ValueError: Gdy treść jest pusta albo rodzaj zmiany jest zły.
            LookupError: Gdy wersja bazowa nie istnieje.
        """
        if not content.strip():
            raise ValueError("Treść promptu nie może być pusta.")
        cursor.execute(
            """
            SELECT prompt_id, major_version, minor_version, prompt
            FROM verification_prompt_versions WHERE id = %s
            """,
            (base_version_id,),
        )
        base = cursor.fetchone()
        if base is None:
            raise LookupError("Nie znaleziono wersji bazowej promptu.")
        base_content = str(base[3])
        normalized_content = content.replace("\r\n", "\n").replace("\r", "\n")
        normalized_base_content = (
            base_content.replace("\r\n", "\n").replace("\r", "\n")
        )
        if normalized_content == normalized_base_content:
            raise ValueError(
                "Treść promptu nie uległa zmianie; nowa wersja nie została utworzona."
            )
        prompt_id = int(base[0])
        cursor.execute(
            "SELECT id FROM prompts WHERE id = %s FOR UPDATE", (prompt_id,)
        )
        cursor.execute(
            """
            SELECT major_version, minor_version
            FROM verification_prompt_versions WHERE prompt_id = %s
            """,
            (prompt_id,),
        )
        existing = [PromptVersion(int(row[0]), int(row[1])) for row in cursor.fetchall()]
        new_version = PromptVersion(int(base[1]), int(base[2])).next_after(
            existing, bump
        )
        version_id = VerificationPromptStore._insert_version(
            cursor, prompt_id, new_version, content
        )
        return version_id, new_version

    @staticmethod
    def assign(
        cursor: Any, algorithm_id: int, provider_id: str, version_id: int
    ) -> None:
        """Przypisuje wersję wyłącznie wskazanej parze algorytm + dostawca.

        Dozwolone są tylko wersje z rodziny promptu tej pary (rodzina
        aktualnie przypisanej wersji albo, gdy brak przypisania, rodzina
        domyślna algorytmu).

        Raises:
            LookupError: Gdy algorytm lub wersja nie istnieją.
            ValueError: Gdy wersja nie należy do rodziny promptu tej pary.
        """
        cursor.execute(
            "SELECT id FROM algorithms WHERE id = %s FOR UPDATE",
            (algorithm_id,),
        )
        if cursor.fetchone() is None:
            raise LookupError("Nie znaleziono algorytmu.")
        cursor.execute(
            "SELECT prompt_id FROM verification_prompt_versions WHERE id = %s",
            (version_id,),
        )
        version_row = cursor.fetchone()
        if version_row is None:
            raise LookupError("Nie znaleziono wersji promptu.")
        allowed_prompt_id = VerificationPromptStore._pair_prompt_id(
            cursor, algorithm_id, provider_id
        )
        if allowed_prompt_id is None or int(version_row[0]) != allowed_prompt_id:
            raise ValueError(
                "Wybrana wersja nie należy do promptu tej pary algorytm + AI."
            )
        cursor.execute(
            """
            INSERT INTO verification_prompt_assignments
                (algorithm_id, provider_id, prompt_version_id)
            VALUES (%s, %s, %s)
            ON DUPLICATE KEY UPDATE
                prompt_version_id = VALUES(prompt_version_id),
                assigned_at_utc = UTC_TIMESTAMP(6)
            """,
            (algorithm_id, provider_id, version_id),
        )

    @staticmethod
    def _pair_prompt_id(
        cursor: Any, algorithm_id: int, provider_id: str
    ) -> int | None:
        """Zwraca rodzinę promptu pary albo None, gdy nie da się jej ustalić."""
        cursor.execute(
            """
            SELECT version.prompt_id
            FROM verification_prompt_assignments AS assignment
            JOIN verification_prompt_versions AS version
                ON version.id = assignment.prompt_version_id
            WHERE assignment.algorithm_id = %s AND assignment.provider_id = %s
            """,
            (algorithm_id, provider_id),
        )
        row = cursor.fetchone()
        if row is not None:
            return int(row[0])
        cursor.execute(
            "SELECT verification_prompt_id FROM algorithms WHERE id = %s",
            (algorithm_id,),
        )
        row = cursor.fetchone()
        return None if row is None or row[0] is None else int(row[0])

    @staticmethod
    def fetch_pair_versions(
        cursor: Any, algorithm_id: int, provider_id: str
    ) -> PairVersionChoices:
        """Zwraca wersje dostępne dla pary (od najnowszej) i bieżące przypisanie.

        Raises:
            LookupError: Gdy algorytm nie istnieje.
        """
        cursor.execute(
            "SELECT id FROM algorithms WHERE id = %s", (algorithm_id,)
        )
        if cursor.fetchone() is None:
            raise LookupError("Nie znaleziono algorytmu.")
        prompt_id = VerificationPromptStore._pair_prompt_id(
            cursor, algorithm_id, provider_id
        )
        if prompt_id is None:
            return PairVersionChoices(None, [])
        cursor.execute(
            """
            SELECT id, major_version, minor_version
            FROM verification_prompt_versions WHERE prompt_id = %s
            ORDER BY major_version DESC, minor_version DESC
            """,
            (prompt_id,),
        )
        versions = [
            PromptVersionRecord(
                int(row[0]), prompt_id, PromptVersion(int(row[1]), int(row[2]))
            )
            for row in cursor.fetchall()
        ]
        cursor.execute(
            """
            SELECT prompt_version_id FROM verification_prompt_assignments
            WHERE algorithm_id = %s AND provider_id = %s
            """,
            (algorithm_id, provider_id),
        )
        current = cursor.fetchone()
        return PairVersionChoices(
            None if current is None else int(current[0]), versions
        )

    @staticmethod
    def fetch_version_content(cursor: Any, version_id: int) -> str | None:
        """Zwraca pełną treść jednej wersji albo None, gdy nie istnieje."""
        cursor.execute(
            "SELECT prompt FROM verification_prompt_versions WHERE id = %s",
            (version_id,),
        )
        row = cursor.fetchone()
        return None if row is None else str(row[0])

    @staticmethod
    def fetch_registry(
        cursor: Any, providers: Iterable[tuple[str, str]]
    ) -> list[PromptAssignmentRow]:
        """Buduje widok: jeden wiersz na parę algorytm × dostawca.

        Wiersz zawiera aktualnie przypisaną wersję albo domyślną rodzinę
        promptu algorytmu dla pary bez przypisania.

        Args:
            cursor: Kursor połączenia MySQL.
            providers: Pary (provider_id, nazwa wyświetlana).

        Returns:
            Wiersze posortowane po algorytmie i dostawcy (kolejność konfiguracji).
        """
        provider_list = list(providers)
        cursor.execute(
            "SELECT id, name, verification_prompt_id FROM algorithms ORDER BY id"
        )
        algorithms = cursor.fetchall()
        cursor.execute(
            """
            SELECT assignment.algorithm_id, assignment.provider_id,
                   version.id, version.prompt_id,
                   version.major_version, version.minor_version
            FROM verification_prompt_assignments AS assignment
            JOIN verification_prompt_versions AS version
                ON version.id = assignment.prompt_version_id
            """
        )
        assigned = {
            (int(row[0]), str(row[1])): (
                int(row[2]), int(row[3]), PromptVersion(int(row[4]), int(row[5]))
            )
            for row in cursor.fetchall()
        }
        rows: list[PromptAssignmentRow] = []
        for algorithm_id, algorithm_name, default_prompt_id in algorithms:
            for provider_id, provider_label in provider_list:
                current = assigned.get((int(algorithm_id), provider_id))
                prompt_id = (
                    current[1]
                    if current is not None
                    else (
                        None
                        if default_prompt_id is None
                        else int(default_prompt_id)
                    )
                )
                rows.append(
                    PromptAssignmentRow(
                        int(algorithm_id),
                        str(algorithm_name),
                        provider_id,
                        provider_label,
                        None if current is None else current[0],
                        prompt_id,
                        None if current is None else current[2],
                    )
                )
        return rows

    @staticmethod
    def fetch_for_providers(
        cursor: Any, algorithm_name: str, provider_ids: Sequence[str]
    ) -> dict[str, tuple[int, int, str]]:
        """Wybiera prompty dla rzeczywistych par algorytm + dostawca sygnału.

        Dostawca bez przypisania nie dostaje żadnego promptu (brak wpisu w
        wyniku); nigdy nie używa się promptu innego dostawcy.

        Returns:
            Słownik provider_id -> (prompt_id, version_id, treść).
        """
        if not provider_ids:
            return {}
        placeholders = ", ".join(["%s"] * len(provider_ids))
        cursor.execute(
            f"""
            SELECT assignment.provider_id, version.prompt_id, version.id,
                   version.prompt
            FROM verification_prompt_assignments AS assignment
            JOIN algorithms AS algorithm ON algorithm.id = assignment.algorithm_id
            JOIN verification_prompt_versions AS version
                ON version.id = assignment.prompt_version_id
            WHERE algorithm.name = %s
                AND assignment.provider_id IN ({placeholders})
            """,
            (algorithm_name, *provider_ids),
        )
        return {
            str(row[0]): (int(row[1]), int(row[2]), str(row[3]))
            for row in cursor.fetchall()
        }

    @staticmethod
    def fetch_version_options(cursor: Any) -> list[str]:
        """Zwraca występujące numery wersji posortowane liczbowo (1.9 < 1.10)."""
        cursor.execute(
            """
            SELECT DISTINCT major_version, minor_version
            FROM verification_prompt_versions
            ORDER BY major_version, minor_version
            """
        )
        return [
            str(PromptVersion(int(row[0]), int(row[1])))
            for row in cursor.fetchall()
        ]
