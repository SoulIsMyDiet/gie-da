"""Kodowanie propozycji rzeczywistych transakcji do TSV dla klienta C++."""

# Backend
from __future__ import annotations

from typing import Any, Dict, Optional
from urllib.parse import quote

# Kolejność kolumn musi odpowiadać RealTradeProposalCodec w C++.
PROPOSAL_TSV_COLUMNS = (
    "id", "signal_id", "transaction_id", "filter_id", "direction",
    "sim_entry_price", "sim_take_profit", "sim_stop_loss",
    "take_profit_distance", "stop_loss_distance", "amount_pln",
    "expires_at_utc", "signal_datetime", "product", "algorithm_name",
    "ai_name", "ai_decision", "prompt_version",
)

# Kolumny tekstowe kodowane procentowo (mogą zawierać tabulatory itp.).
_TEXT_COLUMNS = frozenset((
    "product", "algorithm_name", "ai_name", "ai_decision", "prompt_version",
))


def encode_proposal_row(
    proposal: Dict[str, Any], default_amount_pln: Optional[str]
) -> str:
    """Koduje propozycję jako wiersz TSV.

    Brak wartości (np. brak AI) jest zapisywany jako pusty tekst, a nie
    jako zero. Kwota pochodzi z propozycji albo, gdy jeszcze nie została
    wybrana, z domyślnej kwoty filtra.

    :param proposal: Słownik z ``RealTradeProposalRepository``.
    :param default_amount_pln: Domyślna kwota filtra (tekst) lub None.
    :return: Wiersz TSV bez znaku końca linii.
    """
    values = dict(proposal)
    if values.get("amount_pln") is None:
        values["amount_pln"] = default_amount_pln
    fields = []
    for column in PROPOSAL_TSV_COLUMNS:
        value = values.get(column)
        text = "" if value is None else str(value)
        fields.append(
            quote(text, safe="") if column in _TEXT_COLUMNS else text
        )
    return "\t".join(fields)
