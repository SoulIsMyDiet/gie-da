#pragma once

#include <cstdint>
#include <string>

#include "LiveQuote.h"
#include "RealTradeProposal.h"

/**
 * Wynik oceny, czy kwotowanie nadaje się do podjęcia decyzji (Backend).
 */
enum class QuoteStatus {
    Ok,
    Unavailable,
    Delayed,
    Stale,
    Invalid,
    UnknownTick
};

/**
 * Poziomy rynkowe przeliczone na podstawie bieżącej ceny.
 */
struct MarketLevels {
    double entryPrice = 0.0;
    double takeProfit = 0.0;
    double stopLoss = 0.0;
};

/**
 * Wylicza proponowaną cenę wejścia oraz TP i SL z zachowaniem odległości
 * z symulacji. Klasa jest czysta (bez sieci i WinAPI), więc łatwo ją testować.
 */
class TradePriceCalculator {
public:
    /**
     * Ocenia kwotowanie pod kątem użyteczności do decyzji.
     * @param quote Kwotowanie z IBKR.
     * @param nowUtcMs Bieżący czas (UTC, ms).
     * @param maximumAgeMs Maksymalny wiek kwotowania.
     * @return Ok tylko dla świeżych, prawidłowych danych na żywo z krokiem ceny.
     */
    static QuoteStatus evaluateQuote(
        const LiveQuote& quote, std::int64_t nowUtcMs,
        std::int64_t maximumAgeMs);

    /**
     * Zwraca polski opis statusu kwotowania do pokazania użytkownikowi.
     */
    static std::string describeStatus(QuoteStatus status);

    /**
     * Liczy poziomy: LONG wchodzi po ask (TP = wejście + odległość TP,
     * SL = wejście - odległość SL), SHORT po bid (odwrotnie).
     * Wszystkie ceny są zaokrąglane do minimalnego kroku ceny.
     * @param proposal Propozycja z odległościami TP/SL.
     * @param quote Kwotowanie, które przeszło evaluateQuote.
     * @param levels Otrzymuje wynik.
     * @param error Otrzymuje powód odrzucenia poziomów.
     * @return false, jeśli poziomy są nieprawidłowe (np. SL po złej stronie
     *         po zaokrągleniu albo cena niedodatnia).
     */
    static bool computeLevels(
        const RealTradeProposal& proposal, const LiveQuote& quote,
        MarketLevels& levels, std::string& error);

    /**
     * Zaokrągla cenę do najbliższej wielokrotności kroku ceny.
     * @param price Cena do zaokrąglenia.
     * @param tick Krok ceny większy od zera.
     */
    static double roundToTick(double price, double tick);

    /**
     * Sprawdza kolejność poziomów: LONG sl < wejście < tp, SHORT odwrotnie.
     */
    static bool levelsAreConsistent(
        TradeDirection direction, const MarketLevels& levels);
};
