#pragma once

#include "CTraderModels.h"

#include <string>
#include <vector>

/**
 * Komunikacja z endpointami cTrader lokalnego API. Backend.
 * Wszystkie metody zwracają false i opis problemu zamiast rzucać wyjątki.
 */
class CTraderApiClient {
public:
    /** Pobiera stan konfiguracji i autoryzacji. */
    static bool fetchStatus(CTraderStatus& status, std::string& error);

    /** Rozpoczyna logowanie i zwraca adres strony cTrader. */
    static bool startAuthorization(std::string& url, std::string& error);

    /** Pobiera rachunki bieżącego środowiska (może potrwać kilka sekund). */
    static bool fetchAccounts(
        std::vector<CTraderAccount>& accounts, std::string& error);

    /** Zapisuje rachunek o podanym identyfikatorze (same cyfry). */
    static bool selectAccount(const std::string& accountId, std::string& error);
};
