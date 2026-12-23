"""Schemat bazy danych modułu rzeczywistego handlu."""

# Backend
from __future__ import annotations

from typing import Any

# Statusy propozycji: od wykrycia sygnału do ostatecznej decyzji.
PROPOSAL_STATUSES = (
    "proposed",    # wykryta przez filtr, jeszcze niepokazana w oknie
    "presented",   # okno potwierdzenia zostało pokazane użytkownikowi
    "approving",   # kliknięto „Zgoda”, trwa walidacja i wysyłka (blokada)
    "ordered",     # zlecenie zostało zapisane i przekazane do IBKR
    "declined",    # użytkownik kliknął „Anuluj”
    "expired",     # propozycja straciła ważność bez decyzji
    "rejected",    # walidacja przed wysyłką nie pozwoliła złożyć zlecenia
)

# Statusy zlecenia rozróżniane przez aplikację.
ORDER_STATUSES = (
    "submitting",      # zapis w bazie przed wysyłką do IBKR
    "sent",            # wysłane do IBKR, brak potwierdzenia
    "accepted",        # IBKR potwierdziło przyjęcie (PreSubmitted/Submitted)
    "working",         # zlecenie oczekuje na realizację
    "partially_filled",
    "filled",
    "cancelled",
    "rejected",
    "unknown",         # brak pewności po zerwaniu połączenia – do weryfikacji
    "comm_error",      # błąd komunikacji
)


def _enum_values(values: tuple) -> str:
    """Zamienia krotkę nazw na listę wartości ENUM w składni SQL.

    :param values: Stałe, zaufane nazwy statusów.
    :return: Tekst w postaci ``'a', 'b'``.
    """
    return ", ".join(f"'{value}'" for value in values)


def _add_order_columns_if_missing(cursor: Any) -> None:
    """Dodaje do istniejącej tabeli zleceń kolumny potrzebne do porównań.

    Migracja jest idempotentna i nie zmienia istniejących rekordów: starsze
    zlecenia dostają NULL (nieznane), a nie wymyślone wartości.

    :param cursor: Otwarty kursor MySQL.
    :raises mysql.connector.Error: Gdy baza odrzuci polecenie.
    """
    for column, definition in (
        ("planned_entry_price", "DECIMAL(20, 10) NULL"),
        ("contract_multiplier", "DECIMAL(20, 6) NULL"),
    ):
        cursor.execute(
            "SELECT COUNT(*) FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA = DATABASE() "
            "AND TABLE_NAME = 'real_trade_orders' AND COLUMN_NAME = %s",
            (column,),
        )
        if cursor.fetchone()[0] == 0:
            cursor.execute(
                f"ALTER TABLE real_trade_orders ADD COLUMN {column} "
                f"{definition} AFTER filled_quantity"
            )


def initialize_schema(cursor: Any) -> None:
    """Tworzy brakujące tabele modułu bez ruszania istniejących danych.

    :param cursor: Otwarty kursor MySQL.
    :raises mysql.connector.Error: Gdy baza odrzuci polecenie.
    """
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS real_trade_filters (
            id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
            name VARCHAR(100) NOT NULL,
            filters_json LONGTEXT NOT NULL,
            is_active BOOLEAN NOT NULL DEFAULT FALSE,
            baseline_signal_id BIGINT UNSIGNED NOT NULL DEFAULT 0,
            max_signal_age_seconds INT UNSIGNED NOT NULL DEFAULT 300,
            default_amount_pln DECIMAL(12, 2) NOT NULL DEFAULT 10.00,
            activated_at_utc DATETIME(6) NULL,
            created_at_utc DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
            updated_at_utc DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)
                ON UPDATE CURRENT_TIMESTAMP(6),
            UNIQUE KEY uq_real_trade_filters_name (name),
            INDEX idx_real_trade_filters_active (is_active)
        ) ENGINE=InnoDB DEFAULT CHARACTER SET utf8mb4
        COLLATE utf8mb4_unicode_ci
        """
    )
    # Jedna propozycja na sygnał (UNIQUE signal_id) – ochrona przed duplikatem.
    cursor.execute(
        f"""
        CREATE TABLE IF NOT EXISTS real_trade_proposals (
            id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
            signal_id BIGINT UNSIGNED NOT NULL,
            transaction_id BIGINT UNSIGNED NOT NULL,
            filter_id BIGINT UNSIGNED NOT NULL,
            status ENUM({_enum_values(PROPOSAL_STATUSES)})
                NOT NULL DEFAULT 'proposed',
            product VARCHAR(32) NOT NULL,
            direction ENUM('long', 'short') NOT NULL,
            algorithm_name VARCHAR(255) NOT NULL,
            ai_name VARCHAR(255) NULL,
            ai_decision VARCHAR(16) NULL,
            prompt_version VARCHAR(16) NULL,
            signal_datetime DATETIME(6) NOT NULL,
            sim_entry_price DECIMAL(20, 10) NOT NULL,
            sim_take_profit DECIMAL(20, 10) NOT NULL,
            sim_stop_loss DECIMAL(20, 10) NOT NULL,
            take_profit_distance DECIMAL(20, 10) NOT NULL,
            stop_loss_distance DECIMAL(20, 10) NOT NULL,
            amount_pln DECIMAL(12, 2) NULL,
            expires_at_utc DATETIME(6) NOT NULL,
            created_at_utc DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
            presented_at_utc DATETIME(6) NULL,
            decided_at_utc DATETIME(6) NULL,
            decision_note VARCHAR(500) NULL,
            UNIQUE KEY uq_real_trade_proposals_signal (signal_id),
            INDEX idx_real_trade_proposals_status (status, id),
            CONSTRAINT fk_real_trade_proposals_signal
                FOREIGN KEY (signal_id) REFERENCES signals(id)
                ON DELETE RESTRICT,
            CONSTRAINT fk_real_trade_proposals_transaction
                FOREIGN KEY (transaction_id) REFERENCES `transactions`(id)
                ON DELETE RESTRICT,
            CONSTRAINT fk_real_trade_proposals_filter
                FOREIGN KEY (filter_id) REFERENCES real_trade_filters(id)
                ON DELETE RESTRICT
        ) ENGINE=InnoDB DEFAULT CHARACTER SET utf8mb4
        COLLATE utf8mb4_unicode_ci
        """
    )
    # Jedno zlecenie na propozycję (UNIQUE proposal_id i order_ref).
    cursor.execute(
        f"""
        CREATE TABLE IF NOT EXISTS real_trade_orders (
            id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
            proposal_id BIGINT UNSIGNED NOT NULL,
            environment ENUM('paper', 'live') NOT NULL,
            account_id VARCHAR(32) NOT NULL,
            order_ref VARCHAR(64) NOT NULL,
            entry_order_id INT NULL,
            take_profit_order_id INT NULL,
            stop_loss_order_id INT NULL,
            entry_perm_id BIGINT NULL,
            status ENUM({_enum_values(ORDER_STATUSES)})
                NOT NULL DEFAULT 'submitting',
            ib_status VARCHAR(32) NULL,
            amount_pln DECIMAL(12, 2) NOT NULL,
            fx_rate_to_pln DECIMAL(20, 10) NULL,
            currency VARCHAR(8) NOT NULL,
            quantity DECIMAL(20, 6) NOT NULL,
            filled_quantity DECIMAL(20, 6) NOT NULL DEFAULT 0,
            planned_entry_price DECIMAL(20, 10) NULL,
            contract_multiplier DECIMAL(20, 6) NULL,
            entry_limit_price DECIMAL(20, 10) NOT NULL,
            take_profit_price DECIMAL(20, 10) NOT NULL,
            stop_loss_price DECIMAL(20, 10) NOT NULL,
            quote_bid DECIMAL(20, 10) NULL,
            quote_ask DECIMAL(20, 10) NULL,
            quote_received_at_utc DATETIME(6) NULL,
            manually_modified BOOLEAN NOT NULL DEFAULT FALSE,
            last_error VARCHAR(500) NULL,
            submitted_at_utc DATETIME(6) NULL,
            created_at_utc DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
            updated_at_utc DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)
                ON UPDATE CURRENT_TIMESTAMP(6),
            UNIQUE KEY uq_real_trade_orders_proposal (proposal_id),
            UNIQUE KEY uq_real_trade_orders_ref (order_ref),
            INDEX idx_real_trade_orders_status (status, id),
            CONSTRAINT fk_real_trade_orders_proposal
                FOREIGN KEY (proposal_id) REFERENCES real_trade_proposals(id)
                ON DELETE RESTRICT
        ) ENGINE=InnoDB DEFAULT CHARACTER SET utf8mb4
        COLLATE utf8mb4_unicode_ci
        """
    )
    _add_order_columns_if_missing(cursor)
    # Realizacje z IBKR; exec_id jest unikalny, więc powtórki są pomijane.
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS real_trade_executions (
            id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
            order_id BIGINT UNSIGNED NOT NULL,
            exec_id VARCHAR(64) NOT NULL,
            ib_order_id INT NULL,
            role ENUM('entry', 'take_profit', 'stop_loss', 'other')
                NOT NULL DEFAULT 'other',
            side VARCHAR(8) NOT NULL,
            quantity DECIMAL(20, 6) NOT NULL,
            price DECIMAL(20, 10) NOT NULL,
            commission DECIMAL(20, 6) NULL,
            commission_currency VARCHAR(8) NULL,
            executed_at_utc DATETIME(6) NOT NULL,
            created_at_utc DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
            UNIQUE KEY uq_real_trade_executions_exec (exec_id),
            INDEX idx_real_trade_executions_order (order_id),
            CONSTRAINT fk_real_trade_executions_order
                FOREIGN KEY (order_id) REFERENCES real_trade_orders(id)
                ON DELETE RESTRICT
        ) ENGINE=InnoDB DEFAULT CHARACTER SET utf8mb4
        COLLATE utf8mb4_unicode_ci
        """
    )
    # Dziennik zdarzeń: odpowiedzi IBKR, decyzje i błędy (bez haseł i kodów).
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS real_trade_events (
            id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
            proposal_id BIGINT UNSIGNED NULL,
            order_id BIGINT UNSIGNED NULL,
            event_type VARCHAR(64) NOT NULL,
            details TEXT NULL,
            created_at_utc DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
            INDEX idx_real_trade_events_proposal (proposal_id, id),
            INDEX idx_real_trade_events_order (order_id, id)
        ) ENGINE=InnoDB DEFAULT CHARACTER SET utf8mb4
        COLLATE utf8mb4_unicode_ci
        """
    )
