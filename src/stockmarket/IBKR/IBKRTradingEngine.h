#pragma once

#include "OrderEvents.h"
#include "TradingPorts.h"

#include "Contract.h"
#include "CommissionAndFeesReport.h"
#include "EClientSocket.h"
#include "EWrapper.h"
#include "Execution.h"
#include "Order.h"

#include <atomic>
#include <condition_variable>
#include <cstdint>
#include <deque>
#include <functional>
#include <map>
#include <memory>
#include <mutex>
#include <set>
#include <string>
#include <unordered_map>
#include <vector>

/**
 * Silnik zleceń IBKR (Backend).
 *
 * Działa na istniejącym połączeniu IBGatewayClient – nie tworzy drugiego
 * gniazda. Wszystkie wywołania EClientSocket wykonuje wyłącznie na wątku
 * połączenia (metoda pump), bo klient IBKR nie jest bezpieczny wątkowo.
 * Implementuje OrderGateway dla serwisu zatwierdzania i przekazuje zdarzenia
 * z IBKR do OrderEventSink.
 */
class IBKRTradingEngine final : public OrderGateway {
public:
    // Tworzy kontrakt dla produktu z bazy; false, gdy produkt nieobsługiwany.
    using ContractFactory =
        std::function<bool(const std::string& product, Contract& contract)>;
    // Zwraca środek kwotowania pary (np. "USD/MXN") albo 0 przy braku danych.
    using MidLookup = std::function<double(const std::string& pair)>;

    /**
     * @param sink Odbiorca zdarzeń z IBKR (statusy, realizacje, prowizje).
     * @param contractFactory Fabryka kontraktów dla produktów.
     * @param tradableProducts Produkty, dla których pobieramy szczegóły
     *        kontraktu (minimalny krok ceny, minimalna ilość itd.).
     * @param midLookup Źródło środka kwotowania dla par spoza PLN.
     */
    IBKRTradingEngine(
        OrderEventSink& sink, ContractFactory contractFactory,
        std::vector<std::string> tradableProducts, MidLookup midLookup);

    // --- Wątek połączenia IBKR ---
    /** Rozpoczyna sesję: szczegóły kontraktów, kursy PLN, uzgadnianie. */
    void onConnected(EClientSocket& client);
    /** Kończy sesję; brak połączenia blokuje nowe zlecenia. */
    void onDisconnected();
    /** Wykonuje polecenia oczekujące na wątku połączenia. */
    void pump(EClientSocket& client);

    // --- Callbacki EWrapper (wątek połączenia) ---
    void onNextValidId(int orderId);
    void onManagedAccounts(const std::string& accountsList);
    void onContractDetails(int requestId, const ContractDetails& details);
    void onOrderStatus(
        int orderId, const std::string& status, Decimal filled,
        Decimal remaining, long long permId, int parentId);
    void onOpenOrder(int orderId, const Contract& contract, const Order& order);
    void onOpenOrderEnd();
    void onExecDetails(
        int requestId, const Contract& contract, const Execution& execution);
    void onExecDetailsEnd();
    void onCommission(const CommissionAndFeesReport& report);
    /** Błąd dotyczący zlecenia o znanym identyfikatorze. */
    void onError(int id, int errorCode, const std::string& errorString);
    /** Zwraca true, jeśli tick dotyczył kursu PLN i został zużyty. */
    bool onTickPrice(int requestId, TickType tickType, double price);

    // --- OrderGateway (wątki aplikacji) ---
    bool isConnected() const override;
    TradingEnvironment environment() const override;
    std::string accountId() const override;
    ContractSpec contractSpec(const std::string& product) const override;
    double plnPerUnit(const std::string& currency) const override;
    bool reserveOrderIds(OrderIds& ids, std::string& error) override;
    bool submitBracket(
        const BracketOrderRequest& request, std::string& error) override;

private:
    // Polecenie wysłania zlecenia przekazywane na wątek połączenia.
    struct SubmitCommand {
        BracketOrderRequest request;
        std::mutex mutex;
        std::condition_variable done;
        enum class State { Pending, Running, Finished, Abandoned };
        State state = State::Pending;
        bool succeeded = false;
        std::string error;
    };
    struct FxRate {
        double bid = 0.0;
        double ask = 0.0;
        std::int64_t receivedAtUtcMs = 0;
    };

    void emitStatus(
        const std::string& orderRef, const std::string& ibStatus,
        double filled, double remaining, long long permId);
    void sendBracket(EClientSocket& client, SubmitCommand& command);
    bool isOwnOrderRef(const std::string& orderRef) const;
    std::string refForOrderId(int orderId) const;

    OrderEventSink& sink_;
    ContractFactory contractFactory_;
    std::vector<std::string> products_;
    MidLookup midLookup_;

    mutable std::mutex mutex_;
    std::atomic<bool> connected_{false};
    std::string accountId_;
    TradingEnvironment environment_ = TradingEnvironment::Unknown;
    int nextOrderId_ = 0;
    std::map<std::string, ContractSpec> specs_;
    std::map<int, FxRate> fxByRequestId_;
    std::unordered_map<int, std::string> refByOrderId_;
    std::set<int> entryOrderIds_;
    // Odwołania zleceń, których wejście IBKR odrzucił (do tłumienia błędów TP/SL).
    std::set<std::string> rejectedRefs_;
    std::set<std::string> seenOrderRefs_;
    bool openOrdersEnded_ = false;
    bool executionsEnded_ = false;
    bool reconciliationReported_ = false;

    std::mutex commandMutex_;
    std::deque<std::shared_ptr<SubmitCommand>> commands_;
    bool sessionStartPending_ = false;
};
