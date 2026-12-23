#pragma once

#include <array>
#include <string>
#include <vector>

/**
 * Jeden wiersz zestawienia „LIVE / Symulacja” (Backend).
 * Puste pole oznacza brak danych – nie zero.
 */
struct ComparisonRow {
    // Kolejność odpowiada kolumnom TSV z endpointu /comparison/table.
    static constexpr std::size_t columnCount = 33;
    std::array<std::string, columnCount> cells;
};

/**
 * Podsumowanie wszystkich rekordów po filtrach (Backend).
 * Puste pole oznacza, że metryka nie jest dostępna dla żadnego rekordu.
 */
struct ComparisonSummary {
    static constexpr std::size_t fieldCount = 17;
    std::array<std::string, fieldCount> fields;
};

/** Wynik pobrania zestawienia: podsumowanie i widoczne wiersze. */
struct ComparisonTable {
    ComparisonSummary summary;
    std::vector<ComparisonRow> rows;
};

/** Filtry widoku; puste pole oznacza „bez filtra”. */
struct ComparisonFilters {
    std::string dateFrom;
    std::string dateTo;
    std::string algorithm;
    std::string product;
    std::string direction;
    std::string environment;
    std::string status;
    std::string result;
    std::string slippageKind;
};
