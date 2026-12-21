"""Zapis i odczyt filtrów rzeczywistych transakcji."""

# Backend
from __future__ import annotations

import json
from decimal import Decimal
from typing import Any, Callable, Dict, List, Optional

import mysql.connector

# Walidator zwraca ValueError, gdy filtry mają nieprawidłową zawartość.
FilterValidator = Callable[[Dict[str, List[str]]], None]

MIN_SIGNAL_AGE_SECONDS = 30
MAX_SIGNAL_AGE_SECONDS = 3600


class FilterNameConflictError(ValueError):
    """Filtr o takiej nazwie już istnieje."""


class FilterNotFoundError(LookupError):
    """Filtr o podanym identyfikatorze nie istnieje."""


class RealTradeFilterRepository:
    """Tworzy, edytuje i przełącza filtry rzeczywistych transakcji."""

    def __init__(
        self,
        database_settings: Dict[str, Any],
        validate_filters: FilterValidator,
    ) -> None:
        """Zapamiętuje połączenie z bazą i walidator filtrów raportu.

        :param database_settings: Ustawienia połączenia MySQL.
        :param validate_filters: Funkcja używająca tych samych reguł co
            widok „Transakcje”; rzuca ValueError dla błędnych filtrów.
        """
        self.database_settings = database_settings
        self._validate_filters = validate_filters

    def _prepare_filters(
        self, filters: Dict[str, List[str]]
    ) -> Dict[str, List[str]]:
        """Usuwa puste kryteria i sprawdza, że zostało co najmniej jedno.

        Pusty filtr pasowałby do każdego sygnału i zalewał użytkownika
        propozycjami, dlatego jest odrzucany.

        :param filters: Kryteria w formacie widoku „Transakcje”.
        :return: Oczyszczone kryteria.
        :raises ValueError: Gdy brak kryteriów lub są nieprawidłowe.
        """
        cleaned = {
            str(column): [str(value) for value in values]
            for column, values in filters.items()
            if values
        }
        if not cleaned:
            raise ValueError("Filtr musi zawierać co najmniej jedno kryterium.")
        self._validate_filters(cleaned)
        return cleaned

    @staticmethod
    def _validate_settings(
        name: str, max_signal_age_seconds: int, default_amount_pln: Decimal
    ) -> str:
        """Sprawdza nazwę, ważność propozycji i domyślną kwotę.

        :return: Nazwa po usunięciu białych znaków.
        :raises ValueError: Gdy wartość jest poza dozwolonym zakresem.
        """
        clean_name = name.strip()
        if not 1 <= len(clean_name) <= 100:
            raise ValueError("Nazwa filtra musi mieć od 1 do 100 znaków.")
        if not (
            MIN_SIGNAL_AGE_SECONDS
            <= max_signal_age_seconds
            <= MAX_SIGNAL_AGE_SECONDS
        ):
            raise ValueError(
                "Ważność propozycji musi mieścić się w przedziale "
                f"{MIN_SIGNAL_AGE_SECONDS}-{MAX_SIGNAL_AGE_SECONDS} s."
            )
        if not Decimal("0.01") <= default_amount_pln <= Decimal("1000000"):
            raise ValueError("Domyślna kwota musi być dodatnia.")
        return clean_name

    @staticmethod
    def _row_to_dict(row: Any) -> Dict[str, Any]:
        """Zamienia wiersz SELECT na słownik gotowy do JSON-a."""
        return {
            "id": int(row[0]),
            "name": row[1],
            "filters": json.loads(row[2]),
            "is_active": bool(row[3]),
            "baseline_signal_id": int(row[4]),
            "max_signal_age_seconds": int(row[5]),
            "default_amount_pln": str(row[6]),
            "activated_at_utc": row[7].isoformat() if row[7] else None,
        }

    _SELECT = (
        "SELECT id, name, filters_json, is_active, baseline_signal_id, "
        "max_signal_age_seconds, default_amount_pln, activated_at_utc "
        "FROM real_trade_filters"
    )

    def list_filters(self) -> List[Dict[str, Any]]:
        """Zwraca wszystkie filtry od najstarszego.

        :raises mysql.connector.Error: Gdy odczyt bazy się nie powiedzie.
        """
        connection = mysql.connector.connect(**self.database_settings)
        try:
            cursor = connection.cursor()
            try:
                cursor.execute(self._SELECT + " ORDER BY id")
                return [self._row_to_dict(row) for row in cursor.fetchall()]
            finally:
                cursor.close()
        finally:
            connection.close()

    def create_filter(
        self,
        name: str,
        filters: Dict[str, List[str]],
        max_signal_age_seconds: int,
        default_amount_pln: Decimal,
        is_active: bool,
    ) -> int:
        """Dodaje filtr; aktywny filtr obejmuje tylko przyszłe sygnały.

        :return: Identyfikator nowego filtra.
        :raises ValueError: Gdy dane są błędne.
        :raises FilterNameConflictError: Gdy nazwa jest zajęta.
        :raises mysql.connector.Error: Gdy zapis bazy się nie powiedzie.
        """
        clean_name = self._validate_settings(
            name, max_signal_age_seconds, default_amount_pln
        )
        cleaned_filters = self._prepare_filters(filters)
        connection = mysql.connector.connect(**self.database_settings)
        try:
            cursor = connection.cursor()
            try:
                cursor.execute(
                    "INSERT INTO real_trade_filters (name, filters_json, "
                    "is_active, baseline_signal_id, max_signal_age_seconds, "
                    "default_amount_pln, activated_at_utc) VALUES "
                    "(%s, %s, %s, (SELECT COALESCE(MAX(id), 0) FROM signals), "
                    "%s, %s, IF(%s, UTC_TIMESTAMP(6), NULL))",
                    (
                        clean_name,
                        json.dumps(cleaned_filters, ensure_ascii=False),
                        bool(is_active),
                        max_signal_age_seconds,
                        default_amount_pln,
                        bool(is_active),
                    ),
                )
                connection.commit()
                return int(cursor.lastrowid)
            except mysql.connector.IntegrityError as error:
                connection.rollback()
                raise FilterNameConflictError(
                    "Filtr o takiej nazwie już istnieje."
                ) from error
            finally:
                cursor.close()
        finally:
            connection.close()

    def update_filter(
        self,
        filter_id: int,
        name: str,
        filters: Dict[str, List[str]],
        max_signal_age_seconds: int,
        default_amount_pln: Decimal,
    ) -> None:
        """Edytuje filtr i przesuwa jego granicę na bieżący sygnał.

        Po edycji kryteria mogłyby pasować do starszych sygnałów, dlatego
        granica ``baseline_signal_id`` jest ustawiana na najnowszy sygnał.

        :raises FilterNotFoundError: Gdy filtr nie istnieje.
        :raises FilterNameConflictError: Gdy nazwa jest zajęta.
        """
        clean_name = self._validate_settings(
            name, max_signal_age_seconds, default_amount_pln
        )
        cleaned_filters = self._prepare_filters(filters)
        connection = mysql.connector.connect(**self.database_settings)
        try:
            cursor = connection.cursor()
            try:
                cursor.execute(
                    "UPDATE real_trade_filters SET name = %s, "
                    "filters_json = %s, max_signal_age_seconds = %s, "
                    "default_amount_pln = %s, baseline_signal_id = "
                    "(SELECT COALESCE(MAX(id), 0) FROM signals) "
                    "WHERE id = %s",
                    (
                        clean_name,
                        json.dumps(cleaned_filters, ensure_ascii=False),
                        max_signal_age_seconds,
                        default_amount_pln,
                        filter_id,
                    ),
                )
                matched = cursor.rowcount
                connection.commit()
            except mysql.connector.IntegrityError as error:
                connection.rollback()
                raise FilterNameConflictError(
                    "Filtr o takiej nazwie już istnieje."
                ) from error
            finally:
                cursor.close()
        finally:
            connection.close()
        if matched == 0 and not self._exists(filter_id):
            raise FilterNotFoundError("Filtr nie istnieje.")

    def set_active(self, filter_id: int, active: bool) -> None:
        """Włącza lub wyłącza filtr.

        Włączenie ustawia granicę na najnowszy sygnał, więc stare rekordy
        nigdy nie otworzą propozycji.

        :raises FilterNotFoundError: Gdy filtr nie istnieje.
        """
        connection = mysql.connector.connect(**self.database_settings)
        try:
            cursor = connection.cursor()
            try:
                if active:
                    cursor.execute(
                        "UPDATE real_trade_filters SET is_active = TRUE, "
                        "activated_at_utc = UTC_TIMESTAMP(6), "
                        "baseline_signal_id = "
                        "(SELECT COALESCE(MAX(id), 0) FROM signals) "
                        "WHERE id = %s",
                        (filter_id,),
                    )
                else:
                    cursor.execute(
                        "UPDATE real_trade_filters SET is_active = FALSE "
                        "WHERE id = %s",
                        (filter_id,),
                    )
                connection.commit()
            finally:
                cursor.close()
        finally:
            connection.close()
        if not self._exists(filter_id):
            raise FilterNotFoundError("Filtr nie istnieje.")

    def _exists(self, filter_id: int) -> bool:
        """Sprawdza, czy filtr o danym identyfikatorze istnieje."""
        connection = mysql.connector.connect(**self.database_settings)
        try:
            cursor = connection.cursor()
            try:
                cursor.execute(
                    "SELECT 1 FROM real_trade_filters WHERE id = %s",
                    (filter_id,),
                )
                return cursor.fetchone() is not None
            finally:
                cursor.close()
        finally:
            connection.close()

    def list_active(self) -> List[Dict[str, Any]]:
        """Zwraca aktywne filtry używane przez wyszukiwanie propozycji."""
        connection = mysql.connector.connect(**self.database_settings)
        try:
            cursor = connection.cursor()
            try:
                cursor.execute(self._SELECT + " WHERE is_active = TRUE ORDER BY id")
                return [self._row_to_dict(row) for row in cursor.fetchall()]
            finally:
                cursor.close()
        finally:
            connection.close()

    def get_filter(self, filter_id: int) -> Optional[Dict[str, Any]]:
        """Zwraca jeden filtr albo None."""
        connection = mysql.connector.connect(**self.database_settings)
        try:
            cursor = connection.cursor()
            try:
                cursor.execute(self._SELECT + " WHERE id = %s", (filter_id,))
                row = cursor.fetchone()
                return self._row_to_dict(row) if row else None
            finally:
                cursor.close()
        finally:
            connection.close()
