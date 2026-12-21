#pragma once

#include <cstdint>
#include <string>
#include <vector>

#include "RealTradeFilter.h"
#include "RealTradeProposal.h"

/**
 * Klient lokalnego API modułu rzeczywistego handlu (Backend).
 * Korzysta z tego samego lokalnego API co reszta aplikacji; nie łączy się
 * bezpośrednio z bazą danych ani z IBKR.
 */
class RealTradingClient {
public:
    /**
     * Pobiera wszystkie filtry rzeczywistych transakcji.
     * @param filters Otrzymuje filtry od najstarszego.
     * @param error Otrzymuje opis błędu po stronie API lub transportu.
     * @return true, jeśli pobrano i odczytano wszystkie filtry.
     */
    static bool fetchFilters(
        std::vector<RealTradeFilter>& filters, std::string& error);

    /**
     * Tworzy nowy filtr (id == 0) albo edytuje istniejący.
     * Edycja przesuwa granicę filtra na bieżący sygnał po stronie API.
     * @param filter Filtr do zapisania.
     * @param error Otrzymuje komunikat API (np. zajęta nazwa) lub transportu.
     * @return true, jeśli API potwierdziło zapis.
     */
    static bool saveFilter(const RealTradeFilter& filter, std::string& error);

    /**
     * Włącza lub wyłącza filtr; aktywacja obejmuje tylko nowe sygnały.
     * @param filterId Identyfikator filtra.
     * @param active Docelowy stan.
     * @param error Otrzymuje opis błędu.
     * @return true, jeśli API potwierdziło zmianę.
     */
    static bool setFilterActive(
        std::uint64_t filterId, bool active, std::string& error);

    /**
     * Pobiera propozycje, których okno nie zostało jeszcze pokazane.
     * @param proposals Otrzymuje propozycje od najstarszej.
     * @param error Otrzymuje opis błędu po stronie API lub transportu.
     * @return true, jeśli odpowiedź API była w całości poprawna.
     */
    static bool fetchPendingProposals(
        std::vector<RealTradeProposal>& proposals, std::string& error);

    /**
     * Zapisuje, że okno propozycji zostało pokazane (tylko raz na propozycję).
     * @param proposalId Identyfikator propozycji.
     * @param error Otrzymuje komunikat API (np. 409 – już pokazana).
     * @return true, jeśli API zmieniło stan propozycji.
     */
    static bool markProposalPresented(
        std::uint64_t proposalId, std::string& error);

    /**
     * Zapisuje odrzucenie propozycji; żadne zlecenie nie powstaje.
     * @param proposalId Identyfikator propozycji.
     * @param note Opcjonalna notatka (np. powód), może być pusta.
     * @param error Otrzymuje opis błędu.
     * @return true, jeśli API zapisało odrzucenie.
     */
    static bool declineProposal(
        std::uint64_t proposalId, const std::string& note,
        std::string& error);
};
