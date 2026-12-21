#pragma once

#include <cstddef>
#include <cstdint>
#include <deque>
#include <optional>
#include <set>

#include "RealTradeProposal.h"

/**
 * Kolejka propozycji oczekujących na decyzję (Backend).
 * Pokazuje jedną propozycję naraz; kolejne czekają, więc żadna nie jest
 * gubiona, a pojawienie się nowej nie podmienia treści okna, które
 * użytkownik właśnie ocenia. Klasa nie jest wątkowo bezpieczna – używa się
 * jej wyłącznie w wątku interfejsu.
 */
class RealTradeProposalQueue {
public:
    /**
     * Dodaje propozycję na koniec kolejki.
     * @param proposal Nowa propozycja.
     * @return false, jeśli propozycja o tym id była już w kolejce lub
     *         została wcześniej obsłużona (ochrona przed duplikatem).
     */
    bool push(const RealTradeProposal& proposal);

    /**
     * Zwraca propozycję aktualnie pokazywaną albo pustą wartość.
     */
    const std::optional<RealTradeProposal>& current() const;

    /**
     * Czy aktualnie jest pokazywana jakaś propozycja.
     */
    bool hasCurrent() const;

    /**
     * Kończy bieżącą propozycję i przechodzi do następnej z kolejki.
     * Identyfikator zostaje zapamiętany jako obsłużony.
     * @return true, jeśli po przejściu jest nowa bieżąca propozycja.
     */
    bool finishCurrent();

    /**
     * Zwraca liczbę propozycji czekających za bieżącą.
     */
    std::size_t waitingCount() const;

private:
    std::optional<RealTradeProposal> current_;
    std::deque<RealTradeProposal> waiting_;
    std::set<std::uint64_t> knownIds_;
};
