"""Katalog wymiarów grupowania i analizowanych wartości raportu transakcji."""

# Backend
from __future__ import annotations

from dataclasses import dataclass

from signal_potential_calculator import SignalPotentialCalculator

# Etykieta używana dla grupy, w której wymiar nie ma wartości (NULL).
MISSING_GROUP_LABEL = "(brak)"

# Maksymalna liczba poziomów grupowania w jednym raporcie.
MAX_GROUP_LEVELS = 3

# Poziomy danych: od nich zależy sposób zliczania (deduplikacja sygnałów).
LEVEL_SIGNAL = "signal"
LEVEL_TRANSACTION = "transaction"

# Kolory zgodne ze stylistyką aplikacji (TransactionsPage.cpp).
COLOR_20_MINUTES = "#00BFFF"
COLOR_60_MINUTES = "#001F3F"
COLOR_TRANSACTION = "#8B4513"
COLOR_NEUTRAL = "#000000"
COLOR_ACCEPT = "#008000"
COLOR_DECLINE = "#C80000"


@dataclass(frozen=True)
class GroupingDimension:
    """Opisuje właściwość transakcji, według której można grupować dane.

    :param key: Stały klucz używany w API.
    :param label: Polska nazwa pokazywana w raportach.
    :param expression: Wyrażenie SQL (aliasy s, t, p, ad jak w raporcie tabeli).
    """

    key: str
    label: str
    expression: str


@dataclass(frozen=True)
class AnalyzedMetric:
    """Opisuje wartość liczbową, dla której liczone są statystyki.

    :param key: Stały klucz używany w API.
    :param label: Polska nazwa pokazywana w raportach.
    :param expression: Wyrażenie SQL wartości.
    :param level: LEVEL_SIGNAL lub LEVEL_TRANSACTION (patrz deduplikacja).
    :param color: Kolor w PDF zgodny ze stylistyką aplikacji.
    :param unit: Opis jednostki i sposobu liczenia (trafia do README).
    """

    key: str
    label: str
    expression: str
    level: str
    color: str
    unit: str


def _balance_in_100_pln(balance_expression: str) -> str:
    """Buduje wzór wartości przeliczonej na depozyt 100 zł z dźwignią.

    :param balance_expression: Wyrażenie SQL salda w punktach ceny.
    :return: Wyrażenie SQL zgodne z kalkulatorem potencjału sygnałów.
    """
    return (
        f"TRUNCATE({SignalPotentialCalculator.DEPOSIT_PLN} * "
        f"{SignalPotentialCalculator.LEVERAGE} * "
        f"{balance_expression} / NULLIF(s.price, 0), 5)"
    )


_PLN_UNIT = (
    f"PLN; depozyt {SignalPotentialCalculator.DEPOSIT_PLN} zł, "
    f"dźwignia {SignalPotentialCalculator.LEVERAGE}"
)

GROUPING_DIMENSIONS: dict[str, GroupingDimension] = {
    dimension.key: dimension
    for dimension in (
        GroupingDimension("algorithm_name", "Algorytm", "s.algorithm_name"),
        GroupingDimension("product", "Instrument", "s.product"),
        GroupingDimension("ai_name", "AI weryfikujące", "ad.ai_name"),
        GroupingDimension("ai_decision", "Decyzja AI", "ad.ai_decision"),
        GroupingDimension(
            "verification_prompt_version",
            "Wersja promptu weryfikującego",
            "CONCAT(pv.major_version, '.', pv.minor_version)",
        ),
        GroupingDimension("mode", "Tryb", "ad.`mode`"),
        GroupingDimension("signal_status", "Kierunek sygnału", "s.`signal`"),
        GroupingDimension(
            "ai_decision_status", "Kierunek decyzji AI", "t.ai_decision_status"
        ),
        GroupingDimension(
            "transaction_status", "Status transakcji", "t.transaction_status"
        ),
        GroupingDimension(
            "signal_month",
            "Miesiąc sygnału",
            "DATE_FORMAT(s.`datetime`, '%%Y-%%m')",
        ),
        GroupingDimension(
            "signal_day",
            "Dzień sygnału",
            "DATE_FORMAT(s.`datetime`, '%%Y-%%m-%%d')",
        ),
        GroupingDimension(
            "ai_pts_range",
            "Przedział punktów AI",
            "CASE WHEN ad.ai_pts IS NULL THEN NULL "
            "WHEN ad.ai_pts <= 20 THEN '01-20' "
            "WHEN ad.ai_pts <= 40 THEN '21-40' "
            "WHEN ad.ai_pts <= 60 THEN '41-60' "
            "WHEN ad.ai_pts <= 80 THEN '61-80' ELSE '81-100' END",
        ),
    )
}

ANALYZED_METRICS: dict[str, AnalyzedMetric] = {
    metric.key: metric
    for metric in (
        AnalyzedMetric(
            "transaction_100zl_deal", "Wartość transakcji",
            "t.transaction_100zl_deal", LEVEL_TRANSACTION, COLOR_TRANSACTION,
            _PLN_UNIT,
        ),
        AnalyzedMetric(
            "transaction_saldo", "Saldo transakcji", "t.transaction_saldo",
            LEVEL_TRANSACTION, COLOR_TRANSACTION, "punkty ceny instrumentu",
        ),
        AnalyzedMetric(
            "deal_20",
            "Wartość najwyższego sygnału na interwale 20 min",
            "p.`100zl_deal_20`",
            LEVEL_SIGNAL, COLOR_20_MINUTES, _PLN_UNIT,
        ),
        AnalyzedMetric(
            "deal_60",
            "Wartość najwyższego sygnału na interwale 60 min",
            "p.`100zl_deal_60`",
            LEVEL_SIGNAL, COLOR_60_MINUTES, _PLN_UNIT,
        ),
        AnalyzedMetric(
            "saldo_20_aggr_candles", "Najwyższe saldo sygnału (20 min)",
            "p.saldo_20_aggr_candles", LEVEL_SIGNAL, COLOR_20_MINUTES,
            "punkty ceny instrumentu",
        ),
        AnalyzedMetric(
            "saldo_60_aggr_candles", "Najwyższe saldo sygnału (60 min)",
            "p.saldo_60_aggr_candles", LEVEL_SIGNAL, COLOR_60_MINUTES,
            "punkty ceny instrumentu",
        ),
        AnalyzedMetric(
            "average_saldo_20_minutes", "Średnie saldo (20 min)",
            "p.average_saldo_20_minutes", LEVEL_SIGNAL, COLOR_20_MINUTES,
            "punkty ceny instrumentu",
        ),
        AnalyzedMetric(
            "average_saldo_60_minutes", "Średnie saldo (60 min)",
            "p.average_saldo_60_minutes", LEVEL_SIGNAL, COLOR_60_MINUTES,
            "punkty ceny instrumentu",
        ),
        AnalyzedMetric(
            "average_saldo_20_minutes_100zl",
            "Wartość średniego salda (20 min)",
            _balance_in_100_pln("p.average_saldo_20_minutes"), LEVEL_SIGNAL,
            COLOR_20_MINUTES, _PLN_UNIT,
        ),
        AnalyzedMetric(
            "average_saldo_60_minutes_100zl",
            "Wartość średniego salda (60 min)",
            _balance_in_100_pln("p.average_saldo_60_minutes"), LEVEL_SIGNAL,
            COLOR_60_MINUTES, _PLN_UNIT,
        ),
        AnalyzedMetric(
            "best_candle_20_minute", "Najlepsza świeca (20 min)",
            "p.best_candle_20_minute", LEVEL_SIGNAL, COLOR_20_MINUTES,
            "numer świecy 1-20 (suma nie ma sensu analitycznego)",
        ),
        AnalyzedMetric(
            "best_candle_60_minute", "Najlepsza świeca (60 min)",
            "p.best_candle_60_minute", LEVEL_SIGNAL, COLOR_60_MINUTES,
            "numer świecy 1-60 (suma nie ma sensu analitycznego)",
        ),
        AnalyzedMetric(
            "average_spread", "Średni spread sygnału", "p.average_spread",
            LEVEL_SIGNAL, COLOR_NEUTRAL, "punkty ceny instrumentu",
        ),
        AnalyzedMetric(
            "ai_pts", "Punkty AI", "ad.ai_pts", LEVEL_TRANSACTION,
            COLOR_NEUTRAL, "1-100 (suma nie ma sensu analitycznego)",
        ),
        AnalyzedMetric(
            "time_to_open", "Czas do otwarcia", "t.time_to_open",
            LEVEL_TRANSACTION, COLOR_NEUTRAL, "jednostka jak w tabeli transactions",
        ),
        AnalyzedMetric(
            "time_from_open_to_close", "Czas od otwarcia do zamknięcia",
            "t.time_from_open_to_close", LEVEL_TRANSACTION, COLOR_NEUTRAL,
            "jednostka jak w tabeli transactions",
        ),
        AnalyzedMetric(
            "true_spread", "Spread transakcji", "t.true_spread",
            LEVEL_TRANSACTION, COLOR_NEUTRAL, "punkty ceny instrumentu",
        ),
        AnalyzedMetric(
            "take_profit_distance", "Odległość TP od wejścia",
            "ABS(t.take_profit_price - t.open_price)",
            LEVEL_TRANSACTION, COLOR_NEUTRAL, "punkty ceny instrumentu",
        ),
        AnalyzedMetric(
            "stop_loss_distance", "Odległość SL od wejścia",
            "ABS(t.stop_loss_price - t.open_price)",
            LEVEL_TRANSACTION, COLOR_NEUTRAL, "punkty ceny instrumentu",
        ),
    )
}

# Polskie nazwy kluczy filtrów (także tych spoza wymiarów i wartości).
FILTER_LABELS: dict[str, str] = {
    "signal_era": "Epoka sygnału",
    "signal_datetime": "Data sygnału",
    "signal_id": "ID sygnału",
    "transaction_id": "ID transakcji",
    "ai_decision_reason_msg": "Uzasadnienie AI",
    "best_candle_20_minute": "Najlepsza świeca (20 min)",
    "best_candle_60_minute": "Najlepsza świeca (60 min)",
    "deal_20": "Wartość najwyższego sygnału na interwale 20 min",
    "deal_60": "Wartość najwyższego sygnału na interwale 60 min",
    "saldo_20_aggr_candles": "Najwyższe saldo sygnału (20 min)",
    "saldo_60_aggr_candles": "Najwyższe saldo sygnału (60 min)",
    "selected_candle_balance": "Saldo wybranej świecy",
    **{key: dimension.label for key, dimension in GROUPING_DIMENSIONS.items()},
    **{key: metric.label for key, metric in ANALYZED_METRICS.items()},
}
