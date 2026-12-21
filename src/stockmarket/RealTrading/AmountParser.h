#pragma once

#include <string>

/**
 * Sprawdzanie kwot wpisywanych przez użytkownika (Backend).
 */
class AmountParser {
public:
    /**
     * Sprawdza kwotę w PLN: maksymalnie 2 miejsca po przecinku,
     * od 0,01 do 1 000 000. Dopuszcza przecinek lub kropkę.
     * @param text Tekst z pola formularza.
     * @param normalized Otrzymuje kwotę z kropką dziesiętną.
     * @return true, jeśli kwota jest poprawna; wartość nigdy nie jest
     *         zaokrąglana ani zwiększana automatycznie.
     */
    static bool normalizePln(const std::string& text, std::string& normalized);
};
