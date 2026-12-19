#pragma once

#include <string>
#include <string_view>
#include <vector>

#include "TransactionDetailsModel.h"

// Backend
/**
 * Parsuje odpowiedzi TSV endpointów szczegółów transakcji.
 * Klasa jest czysta (bez sieci i bez Windows API), więc można ją testować.
 */
class TransactionDetailsParser {
public:
    /**
     * Parsuje odpowiedź `/api/transactions/{id}/details`.
     * @param response Tekst odpowiedzi API (linie rozdzielone znakiem nowej linii).
     * @param details Otrzymuje dane; przy błędzie pozostaje niezmieniony.
     * @param error Otrzymuje opis błędu przy niepowodzeniu.
     * @return true, gdy wszystkie linie mają znany typ i poprawny format.
     * @throws std::bad_alloc Gdy brakuje pamięci.
     */
    static bool parseDetails(
        std::string_view response,
        TransactionDetails& details,
        std::string& error);

    /**
     * Parsuje odpowiedź `/api/signals/transactions`.
     * @param response Tekst odpowiedzi API.
     * @param links Otrzymuje listę transakcji sygnału (może być pusta).
     * @param error Otrzymuje opis błędu przy niepowodzeniu.
     * @return true, gdy każda linia ma pięć poprawnych pól.
     */
    static bool parseSignalTransactions(
        std::string_view response,
        std::vector<SignalTransactionLink>& links,
        std::string& error);

    /**
     * Dekoduje tekst zakodowany procentowo (UTF-8).
     * @param encoded Tekst z odpowiedzi API.
     * @param decoded Otrzymuje zdekodowany tekst.
     * @return false przy niepoprawnym kodowaniu.
     */
    static bool decodePercent(std::string_view encoded, std::string& decoded);
};
