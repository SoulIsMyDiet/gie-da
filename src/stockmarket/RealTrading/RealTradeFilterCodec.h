#pragma once

#include <string>
#include <string_view>
#include <vector>

#include "RealTradeFilter.h"

/**
 * Zamienia filtry na tekst wymieniany z lokalnym API i z powrotem.
 * Klasa nie zna WinAPI ani sieci, dzięki czemu można ją testować osobno.
 */
class RealTradeFilterCodec {
public:
    /**
     * Odczytuje tabelę filtrów w formacie TSV zwracaną przez API.
     * @param text Treść odpowiedzi (jeden filtr w wierszu, 6 kolumn).
     * @param filters Otrzymuje odczytane filtry.
     * @param error Otrzymuje opis błędu, gdy odpowiedź jest nieprawidłowa.
     * @return true, jeśli wszystkie wiersze były poprawne.
     */
    static bool parseFilterTable(
        std::string_view text,
        std::vector<RealTradeFilter>& filters,
        std::string& error);

    /**
     * Buduje treść JSON do utworzenia lub edycji filtra.
     * @param filter Filtr do zapisania (pole id jest pomijane).
     * @return Treść JSON w UTF-8.
     */
    static std::string buildFilterJson(const RealTradeFilter& filter);

    /**
     * Zamienia tekst na literał JSON (w cudzysłowie, z ucieczkami).
     * @param text Tekst UTF-8.
     * @return Literał JSON gotowy do wstawienia w treść żądania.
     */
    static std::string quoteJsonString(const std::string& text);

    /**
     * Wyciąga czytelny opis błędu z odpowiedzi FastAPI ({"detail": ...}).
     * @param responseBody Treść odpowiedzi z błędem.
     * @return Opis błędu albo pusty tekst, gdy nie da się go odczytać.
     */
    static std::string extractErrorDetail(std::string_view responseBody);

    /**
     * Zamienia kryteria na krótki opis do tabeli, np. "product: GER30, ES".
     * @param filter Filtr z kryteriami.
     * @return Jednowierszowy opis kryteriów.
     */
    static std::string describeCriteria(const RealTradeFilter& filter);
};
