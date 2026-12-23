#pragma once

#include <string>
#include <string_view>

#include "ComparisonModels.h"

/**
 * Koder/dekoder danych widoku porównania (Backend, bez sieci i okien).
 */
class ComparisonCodec {
public:
    /**
     * Parsuje odpowiedź TSV API: pierwsza linia to podsumowanie, kolejne
     * to wiersze tabeli. Teksty (algorytm, instrument, status itp.) są
     * kodowane procentowo i tu dekodowane.
     * @param text Treść odpowiedzi API.
     * @param table Otrzymuje wynik (czyszczony na początku).
     * @param error Otrzymuje opis błędu przy niepowodzeniu.
     * @return true, jeśli cała odpowiedź jest poprawna.
     */
    static bool parse(
        std::string_view text, ComparisonTable& table, std::string& error);

    /**
     * Buduje zapytanie GET z filtrami; wartości są kodowane procentowo.
     * Puste filtry są pomijane.
     * @param filters Filtry widoku.
     * @return Ścieżka z parametrami zapytania.
     */
    static std::string buildQuery(const ComparisonFilters& filters);
};
