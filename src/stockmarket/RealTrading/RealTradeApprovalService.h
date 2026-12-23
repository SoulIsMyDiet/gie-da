#pragma once

#include <cstdint>
#include <functional>
#include <string>

#include "ApprovalHandler.h"
#include "LiveQuote.h"
#include "TradingPorts.h"

/**
 * Serwis zatwierdzania propozycji (Backend): po kliknięciu „Zgoda” ponownie
 * sprawdza dane, przelicza kwotę na ilość, zapisuje zlecenie i dopiero potem
 * przekazuje je do IBKR. Nie wysyła nic, jeśli którakolwiek kontrola zawiedzie.
 */
class RealTradeApprovalService {
public:
    /**
     * @param gateway Połączenie z brokerem (musi żyć dłużej niż serwis).
     * @param store Zapis w bazie (musi żyć dłużej niż serwis).
     * @param quoteProvider Źródło kwotowań, odczytywane ponownie przy zgodzie.
     * @param nowUtcMs Źródło czasu (UTC, ms) – podmienialne w testach.
     */
    RealTradeApprovalService(
        OrderGateway& gateway, OrderStore& store, QuoteProvider quoteProvider,
        std::function<std::int64_t()> nowUtcMs);

    /**
     * Wykonuje pełny przepływ zatwierdzenia.
     * @param request Dane z okna (propozycja, kwota, poziomy pokazane użytkownikowi).
     * @return accepted=true tylko gdy zlecenie zostało zapisane i przekazane
     *         do wysyłki; komunikat NIE oznacza jeszcze realizacji.
     */
    ApprovalResult approve(const ApprovalRequest& request);

    /** Referencja zlecenia widoczna w IBKR dla danej propozycji. */
    static std::string orderRefFor(std::uint64_t proposalId);

    /**
     * Margines limitu wejścia (5%): o tyle ponad Ask (LONG) lub pod Bid
     * (SHORT) ustawiamy limit zlecenia. To jedyny faktyczny ogranicznik ceny
     * wykonania wysyłany do IBKR; NIE jest to dopuszczalny dryf ceny.
     * 5% jest górną granicą akceptowaną przez OrderSizing::computeEntryLimit.
     */
    static constexpr double entryLimitBuffer = 0.05;
    /**
     * Walidacyjny bufor poślizgu (10%): maksymalna zmiana ceny wejścia
     * względem ceny pokazanej w oknie, po której aplikacja odmawia wysyłki.
     * Nie wpływa na limit wysyłany do IBKR.
     */
    static constexpr double priceDriftTolerance = 0.10;
    /** Maksymalny wiek kwotowania przy wysyłce. */
    static constexpr std::int64_t maximumQuoteAgeMs = 15000;

private:
    ApprovalResult refuse(const std::string& message) const;

    OrderGateway& gateway_;
    OrderStore& store_;
    QuoteProvider quoteProvider_;
    std::function<std::int64_t()> nowUtcMs_;
};
