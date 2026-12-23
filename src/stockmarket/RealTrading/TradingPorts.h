#pragma once

#include <cstdint>
#include <string>

#include "RealTradeProposal.h"

/**
 * Środowisko konta IBKR rozpoznane po numerze konta (Backend).
 * Konta Paper Trading mają numery zaczynające się od „DU”.
 */
enum class TradingEnvironment { Unknown, Paper, Live };

/**
 * Parametry kontraktu IBKR potrzebne do wyliczenia wielkości zlecenia.
 */
struct ContractSpec {
    // false, dopóki IBKR nie zwróci szczegółów kontraktu.
    bool known = false;
    std::string currency;
    double multiplier = 1.0;
    double minTick = 0.0;
    double minimumSize = 0.0;
    double sizeIncrement = 0.0;
    // Czy zlecenia na tym kontrakcie mogą mieć ilość ułamkową.
    bool fractionalAllowed = false;
};

/**
 * Trzy identyfikatory zleceń bracket: wejście oraz TP i SL.
 */
struct OrderIds {
    int entry = 0;
    int takeProfit = 0;
    int stopLoss = 0;
};

/**
 * Kompletne zlecenie bracket gotowe do wysłania do IBKR.
 */
struct BracketOrderRequest {
    std::string product;
    TradeDirection direction = TradeDirection::Long;
    double quantity = 0.0;
    double entryLimit = 0.0;
    double takeProfit = 0.0;
    double stopLoss = 0.0;
    // Referencja widoczna w IBKR (GD-<id propozycji>) – klucz uzgadniania.
    std::string orderRef;
    std::string accountId;
    OrderIds ids;
};

/**
 * Rekord zlecenia zapisywany w bazie PRZED wysyłką do IBKR.
 */
struct NewOrderRecord {
    std::uint64_t proposalId = 0;
    std::string environment;
    std::string accountId;
    std::string orderRef;
    OrderIds ids;
    std::string amountPln;
    double fxRateToPln = 0.0;
    std::string currency;
    double quantity = 0.0;
    // Planowana cena wejścia (Ask dla LONG, Bid dla SHORT) w chwili zgody;
    // odniesienie do liczenia rzeczywistego poślizgu.
    double plannedEntryPrice = 0.0;
    // Mnożnik kontraktu IBKR – potrzebny do przeliczenia wyniku na PLN.
    double contractMultiplier = 0.0;
    double entryLimit = 0.0;
    double takeProfit = 0.0;
    double stopLoss = 0.0;
    double quoteBid = 0.0;
    double quoteAsk = 0.0;
    std::int64_t quoteReceivedAtUtcMs = 0;
};

/**
 * Port do brokera: wszystko, czego serwis zatwierdzania potrzebuje od IBKR.
 * Dzięki niemu logikę można testować bez prawdziwego połączenia.
 */
class OrderGateway {
public:
    virtual ~OrderGateway() = default;

    /** Czy socket do IB Gateway jest połączony i zainicjowany. */
    virtual bool isConnected() const = 0;
    virtual TradingEnvironment environment() const = 0;
    virtual std::string accountId() const = 0;
    virtual ContractSpec contractSpec(const std::string& product) const = 0;
    /** Kurs PLN za jednostkę waluty; 0, gdy brak świeżych danych. */
    virtual double plnPerUnit(const std::string& currency) const = 0;
    /** Rezerwuje trzy unikalne identyfikatory zleceń. */
    virtual bool reserveOrderIds(OrderIds& ids, std::string& error) = 0;
    /**
     * Kolejkuje wysyłkę bracket. false oznacza, że NIC nie zostało wysłane.
     */
    virtual bool submitBracket(
        const BracketOrderRequest& request, std::string& error) = 0;
};

/**
 * Port do bazy: zapis decyzji i zleceń przez lokalne API.
 */
class OrderStore {
public:
    virtual ~OrderStore() = default;

    /** Atomowo blokuje propozycję (ochrona przed podwójnym zleceniem). */
    virtual bool claim(
        std::uint64_t proposalId, const std::string& amountPln,
        std::string& error) = 0;
    /** Zapisuje zlecenie w stanie „submitting” przed wysyłką. */
    virtual bool createOrder(
        const NewOrderRecord& order, std::string& error) = 0;
    /** Zmienia status zlecenia (np. comm_error, gdy nic nie wysłano). */
    virtual bool setOrderStatus(
        const std::string& orderRef, const std::string& status,
        const std::string& note, std::string& error) = 0;
    /** Kończy zatwierdzanie jako ordered albo rejected. */
    virtual bool finish(
        std::uint64_t proposalId, bool ordered, const std::string& note,
        std::string& error) = 0;
};
