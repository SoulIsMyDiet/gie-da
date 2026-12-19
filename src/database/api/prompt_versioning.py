"""Wersjonowanie promptów weryfikujących w formacie główna.podrzędna (np. 1.1)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, Literal

# Backend: wartość filtra oznaczająca decyzję bez przypisanej wersji promptu.
NO_PROMPT_VERSION_FILTER_VALUE = "__none__"
MAXIMUM_VERSION_PART = 65535
_VERSION_PATTERN = re.compile(r"^(\d{1,5})\.(\d{1,5})$")

VersionBump = Literal["minor", "major"]


@dataclass(frozen=True, order=True)
class PromptVersion:
    """Numer wersji promptu porównywany liczbowo, a nie jako tekst.

    Dzięki polom liczbowym wersja 1.10 jest nowsza od 1.9, a sortowanie
    i porównywanie działa dokładnie tak, jak oczekuje użytkownik.
    """

    major: int
    minor: int

    def __post_init__(self) -> None:
        """Sprawdza, czy obie części są liczbami z zakresu SMALLINT UNSIGNED.

        Raises:
            ValueError: Gdy któraś część jest ujemna albo zbyt duża.
        """
        for part in (self.major, self.minor):
            if not isinstance(part, int) or not 0 <= part <= MAXIMUM_VERSION_PART:
                raise ValueError(
                    f"Część wersji musi być liczbą 0-{MAXIMUM_VERSION_PART}."
                )

    @classmethod
    def parse(cls, text: str) -> "PromptVersion":
        """Zamienia tekst w stylu „1.1” na obiekt wersji.

        Args:
            text: Tekst w formacie główna.podrzędna.

        Returns:
            Obiekt wersji.

        Raises:
            ValueError: Gdy tekst nie ma dokładnie formatu liczba.liczba.
        """
        match = _VERSION_PATTERN.match(text.strip()) if isinstance(text, str) else None
        if match is None:
            raise ValueError(
                "Wersja promptu musi mieć format główna.podrzędna, np. 1.1."
            )
        return cls(int(match.group(1)), int(match.group(2)))

    def __str__(self) -> str:
        """Zwraca wersję w formacie wyświetlanym użytkownikowi (np. 1.1)."""
        return f"{self.major}.{self.minor}"

    def next_after(
        self, existing_versions: Iterable["PromptVersion"], bump: VersionBump
    ) -> "PromptVersion":
        """Wylicza wolny numer następnej wersji tego samego promptu.

        Zmiana podrzędna zwiększa część dziesiętną w obrębie bieżącej wersji
        głównej (1.1 -> 1.2); zmiana główna otwiera kolejną wersję główną
        (1.2 -> 2.0). Numer jest zawsze większy od każdego istniejącego.

        Args:
            existing_versions: Wszystkie wersje tego promptu.
            bump: "minor" albo "major".

        Returns:
            Nowy, jeszcze nieużyty numer wersji.

        Raises:
            ValueError: Gdy rodzaj zmiany jest nieznany lub brakuje zakresu.
        """
        versions = list(existing_versions) or [self]
        if bump == "major":
            return PromptVersion(max(item.major for item in versions) + 1, 0)
        if bump == "minor":
            same_major = [
                item.minor for item in versions if item.major == self.major
            ]
            return PromptVersion(self.major, max(same_major, default=-1) + 1)
        raise ValueError("Rodzaj zmiany wersji musi być równy minor albo major.")
