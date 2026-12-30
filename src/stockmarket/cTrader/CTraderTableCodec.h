#pragma once

#include "CTraderModels.h"

#include <string>
#include <string_view>
#include <vector>

/**
 * Czyta proste tabele TSV zwracane przez endpointy cTrader. Backend.
 */
namespace CTraderTableCodec {

/**
 * Odczytuje wiersze "klucz<TAB>wartość" ze stanem integracji.
 * @param table Treść odpowiedzi API.
 * @param status Otrzymuje odczytany stan.
 * @return false, gdy brakuje wymaganych wierszy.
 */
bool parseStatus(std::string_view table, CTraderStatus& status);

/**
 * Odczytuje wiersze "id<TAB>login<TAB>broker<TAB>wybrany".
 * @param table Treść odpowiedzi API (może być pusta).
 * @param accounts Otrzymuje listę rachunków.
 * @return false, gdy któryś wiersz ma zły format.
 */
bool parseAccounts(
    std::string_view table, std::vector<CTraderAccount>& accounts);

} // namespace CTraderTableCodec
