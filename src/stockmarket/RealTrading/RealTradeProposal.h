#pragma once

#include <cstdint>
#include <string>

/**
 * Kierunek proponowanej transakcji.
 */
enum class TradeDirection { Long, Short };

/**
 * Propozycja rzeczywistej transakcji odczytana z lokalnego API (Backend).
 * Wartości symulacji są niezmienne; poziomy rynkowe liczy osobna klasa.
 */
struct RealTradeProposal {
    std::uint64_t id = 0;
    std::uint64_t signalId = 0;
    std::uint64_t transactionId = 0;
    std::uint64_t filterId = 0;
    TradeDirection direction = TradeDirection::Long;
    // Ceny z symulacji (pierwotne, tylko do porównań i podglądu).
    double simulatedEntryPrice = 0.0;
    double simulatedTakeProfit = 0.0;
    double simulatedStopLoss = 0.0;
    // Odległości dodatnie: LONG tp-entry i entry-sl, SHORT entry-tp i sl-entry.
    double takeProfitDistance = 0.0;
    double stopLossDistance = 0.0;
    // Kwota nominalna w PLN jako tekst (np. "10.00"), bez utraty dokładności.
    std::string amountPln;
    // Chwila wygaśnięcia propozycji (UTC, milisekundy od 1970).
    std::int64_t expiresAtUtcMs = 0;
    std::string signalDatetime;
    std::string product;
    std::string algorithmName;
    // Puste teksty oznaczają brak danych (np. sygnał bez weryfikacji AI).
    std::string aiName;
    std::string aiDecision;
    std::string promptVersion;
};
