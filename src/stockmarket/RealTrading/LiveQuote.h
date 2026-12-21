#pragma once

#include <cstdint>
#include <functional>
#include <string>

/**
 * Ostatnie kwotowanie bid/ask instrumentu wraz z czasem odbioru (Backend).
 * Cena ostatniej transakcji nie jest tu używana: do wejścia służy wyłącznie
 * cena, po której można realnie kupić (ask) albo sprzedać (bid).
 */
struct LiveQuote {
    bool bidAvailable = false;
    bool askAvailable = false;
    // Dane opóźnione nie nadają się do wysyłki zleceń.
    bool delayed = false;
    double bid = 0.0;
    double ask = 0.0;
    // Minimalny krok ceny z kontraktu IBKR; 0 oznacza, że jest nieznany.
    double minTick = 0.0;
    // Czas odebrania ostatniego ticka (UTC, ms od 1970); 0 = brak danych.
    std::int64_t receivedAtUtcMs = 0;
};

/**
 * Funkcja dostarczająca kwotowanie dla produktu (np. "GER30").
 * Powinna być szybka i nieblokująca; zwraca pusty LiveQuote przy braku danych.
 */
using QuoteProvider = std::function<LiveQuote(const std::string& product)>;
