"""Definicje czterech alternatywnych wariantów TP/SL oraz oryginału."""

# Backend
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

# Zwiększ przy każdej zmianie reguł symulacji lub liczenia poziomów,
# aby dało się rozpoznać wyniki policzone według starszych zasad.
SIMULATION_RULES_VERSION = 1

ORIGINAL_VARIANT = "original"


@dataclass(frozen=True)
class VariantDefinition:
    """Opisuje jeden wariant: jego klucz, nazwę i zmiany odległości TP/SL.

    Attributes:
        key: Wartość zapisywana w kolumnie variant_type i używana w API.
        label: Polska nazwa wyświetlana użytkownikowi.
        tp_change_percent: Zmiana odległości TP od ceny wejścia w procentach.
        sl_change_percent: Zmiana odległości SL od ceny wejścia w procentach.
    """

    key: str
    label: str
    tp_change_percent: Decimal
    sl_change_percent: Decimal


ALTERNATIVE_VARIANTS: tuple[VariantDefinition, ...] = (
    VariantDefinition("safe", "Bezpieczna", Decimal("-10"), Decimal("-10")),
    VariantDefinition(
        "moderate_tp", "Umiarkowana – zmienione TP", Decimal("15"), Decimal("0")
    ),
    VariantDefinition(
        "moderate_sl", "Umiarkowana – zmienione SL", Decimal("0"), Decimal("15")
    ),
    VariantDefinition("risky", "Ryzykowna", Decimal("10"), Decimal("10")),
)

ALTERNATIVE_VARIANT_KEYS: tuple[str, ...] = tuple(
    variant.key for variant in ALTERNATIVE_VARIANTS
)

# Kolejność używana w selektorach, raportach i eksportach (oryginał pierwszy).
ALL_VARIANT_KEYS: tuple[str, ...] = (ORIGINAL_VARIANT, *ALTERNATIVE_VARIANT_KEYS)

VARIANT_LABELS: dict[str, str] = {
    ORIGINAL_VARIANT: "Oryginalna",
    **{variant.key: variant.label for variant in ALTERNATIVE_VARIANTS},
}

_VARIANTS_BY_KEY = {variant.key: variant for variant in ALTERNATIVE_VARIANTS}


def get_variant_definition(variant_key: str) -> VariantDefinition:
    """Zwraca definicję wariantu alternatywnego.

    Args:
        variant_key: Klucz wariantu (safe, moderate_tp, moderate_sl, risky).

    Returns:
        Definicja z procentowymi zmianami TP i SL.

    Raises:
        ValueError: Gdy klucz nie opisuje wariantu alternatywnego.
    """
    try:
        return _VARIANTS_BY_KEY[variant_key]
    except KeyError:
        raise ValueError(f"Nieznany wariant transakcji: {variant_key!r}.") from None


def validate_variant_key(variant_key: str) -> str:
    """Sprawdza, czy klucz należy do oryginału lub wariantów alternatywnych.

    Args:
        variant_key: Klucz przekazany z API lub aplikacji.

    Returns:
        Ten sam klucz, jeśli jest dozwolony.

    Raises:
        ValueError: Gdy klucz nie znajduje się na liście dozwolonych.
    """
    if variant_key not in VARIANT_LABELS:
        raise ValueError(f"Nieznany wariant transakcji: {variant_key!r}.")
    return variant_key
