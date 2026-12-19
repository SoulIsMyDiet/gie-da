#pragma once

#include <cstdint>
#include <map>
#include <string>
#include <vector>

// Backend
/**
 * Jedna świeca M1 z okna wokół transakcji (czas otwarcia w UTC).
 * Pola bid/ask są puste, gdy baza ich nie zawiera - nie utożsamiamy ich z OHLC.
 */
struct TransactionCandle {
    std::int64_t openEpochUtc = 0;
    double open = 0.0;
    double high = 0.0;
    double low = 0.0;
    double close = 0.0;
    std::string bid;
    std::string ask;
};

/**
 * Jedna decyzja AI powiązana z sygnałem transakcji.
 * Puste teksty oznaczają brak danych w bazie.
 */
struct TransactionAIDecision {
    std::string decisionId;
    std::string transactionId;
    std::string version;
    std::string providerId;
    std::string modelId;
    std::string aiName;
    std::string decision;
    std::string points;
    std::string mode;
    std::string verifiedAtText;
    std::string promptVersion;
    std::string reason;
    std::string afterTransactionMessage;
    std::string fullResponse;
    std::string openPrice;
    std::string takeProfit;
    std::string stopLoss;
    std::string direction;
    std::string transactionStatus;
    bool usedByThisTransaction = false;
};

/**
 * Jeden wiersz porównania wariantów TP/SL (oryginał lub wariant alternatywny).
 */
struct TransactionVariantRow {
    std::string key;
    std::string label;
    std::string takeProfit;
    std::string stopLoss;
    std::string status;
    std::string statusReason;
    std::string exitReason;
    std::string sameCandleConflict;
    std::string candlesToClose;
    std::string saldo;
    std::string deal100;
    std::string closedAtText;
    std::string rulesVersion;
    std::string calculatedAtText;
};

/**
 * Transakcja należąca do tego samego sygnału.
 */
struct TransactionSiblingRow {
    std::string transactionId;
    std::string verifierId;
    std::string mode;
    std::string direction;
    std::string status;
    bool isCurrent = false;
};

/**
 * Próba weryfikacji AI (także nieudana) zapisana dla sygnału.
 */
struct TransactionVerificationAttempt {
    std::string attemptNumber;
    std::string providerId;
    std::string modelId;
    std::string status;
    std::string errorType;
    std::string errorMessage;
    std::string startedAtText;
    std::string completedAtText;
    std::string verificationStatus;
    std::string httpStatus;
};

/**
 * Komplet danych widoku szczegółów transakcji pobrany jednym żądaniem API.
 * Wartości skalarne są w mapie `values` (klucz -> tekst); brak klucza lub pusty
 * tekst oznacza brak danych w bazie.
 */
struct TransactionDetails {
    std::map<std::string, std::string> values;
    std::vector<TransactionSiblingRow> siblings;
    std::vector<TransactionAIDecision> aiDecisions;
    std::vector<TransactionVariantRow> variants;
    std::vector<TransactionVerificationAttempt> attempts;
    std::vector<TransactionCandle> candles;

    /**
     * Zwraca wartość skalarną albo pusty tekst, gdy jej nie ma.
     * @param key Nazwa wartości z odpowiedzi API.
     */
    std::string value(const std::string& key) const {
        const auto found = values.find(key);
        return found == values.end() ? std::string() : found->second;
    }

    /**
     * Sprawdza, czy wartość istnieje i nie jest pusta.
     * @param key Nazwa wartości z odpowiedzi API.
     */
    bool has(const std::string& key) const {
        const auto found = values.find(key);
        return found != values.end() && !found->second.empty();
    }
};

/**
 * Skrót transakcji powiązanej z sygnałem (lista w szczegółach sygnału).
 */
struct SignalTransactionLink {
    std::string transactionId;
    std::string verifierId;
    std::string mode;
    std::string direction;
    std::string status;
};
