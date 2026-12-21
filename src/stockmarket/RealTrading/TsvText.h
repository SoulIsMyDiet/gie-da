#pragma once

#include <string>
#include <string_view>
#include <vector>

/**
 * Wspólne narzędzia do czytania tabel TSV z lokalnego API (Backend).
 * Tekst w komórkach jest kodowany procentowo, aby tabulatory i znaki
 * nowej linii nie psuły struktury tabeli.
 */
namespace TsvText {

/**
 * Dekoduje tekst zakodowany procentowo (UTF-8).
 * @param encoded Tekst z API.
 * @param decoded Otrzymuje zdekodowany tekst.
 * @return false, jeśli kodowanie jest uszkodzone.
 */
bool decodePercent(std::string_view encoded, std::string& decoded);

/**
 * Dzieli tekst po znaku, zachowując puste fragmenty.
 * @param text Tekst do podziału.
 * @param separator Znak rozdzielający.
 * @return Fragmenty (widoki na oryginalny tekst).
 */
std::vector<std::string_view> splitKeepingEmpty(
    std::string_view text, char separator);

} // namespace TsvText
