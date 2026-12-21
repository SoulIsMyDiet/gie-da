#pragma once

#include <functional>
#include <string>

#include "LiveQuote.h"
#include "RealTradeProposal.h"
#include "TradePriceCalculator.h"

/**
 * Dane przekazywane do wysyłki zlecenia po kliknięciu „Zgoda” (Backend).
 * Zawiera ceny przeliczone tuż przed kliknięciem i świeżo zweryfikowane.
 */
struct ApprovalRequest {
    RealTradeProposal proposal;
    // Kwota nominalna w PLN, już sprawdzona (np. "10" lub "2.5").
    std::string amountPln;
    LiveQuote quote;
    MarketLevels levels;
};

/**
 * Wynik próby przekazania zatwierdzonej propozycji do wysyłki.
 */
struct ApprovalResult {
    // true: zlecenie zostało przekazane i okno można zamknąć.
    bool accepted = false;
    // Komunikat dla użytkownika (powód odmowy albo status wysyłki).
    std::string message;
};

/**
 * Funkcja realizująca zatwierdzoną propozycję (wysyłka bracket do IBKR).
 * Gdy jest pusta, wysyłka zleceń jest niedostępna i nic nie jest wysyłane.
 */
using ApprovalHandler = std::function<ApprovalResult(const ApprovalRequest&)>;
