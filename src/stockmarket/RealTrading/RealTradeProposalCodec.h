#pragma once

#include <string>
#include <string_view>
#include <vector>

#include "RealTradeProposal.h"

/**
 * Odczytuje propozycje transakcji z tabeli TSV zwracanej przez API (Backend).
 * Klasa nie zna WinAPI ani sieci, więc można ją testować osobno.
 */
class RealTradeProposalCodec {
public:
    /**
     * Odczytuje tabelę propozycji (18 kolumn, jeden wiersz = jedna propozycja).
     * @param text Treść odpowiedzi API.
     * @param proposals Otrzymuje poprawne propozycje.
     * @param error Otrzymuje opis pierwszego błędnego wiersza.
     * @return true, jeśli wszystkie wiersze były poprawne. Przy błędzie
     *         propozycje z poprawnych wierszy nadal trafiają do listy,
     *         aby jeden uszkodzony wiersz nie zablokował pozostałych.
     */
    static bool parseProposalTable(
        std::string_view text,
        std::vector<RealTradeProposal>& proposals,
        std::string& error);

    /**
     * Zamienia znacznik czasu ISO 8601 (UTC) na milisekundy od 1970.
     * @param isoText Tekst typu "2026-12-22T00:17:44.123456".
     * @param epochMs Otrzymuje wynik.
     * @return false, jeśli format jest nieprawidłowy.
     */
    static bool parseUtcTimestamp(std::string_view isoText, std::int64_t& epochMs);
};
