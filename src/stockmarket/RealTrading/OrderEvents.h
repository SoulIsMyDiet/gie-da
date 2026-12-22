#pragma once

#include <cstdint>
#include <set>
#include <string>

/**
 * Zmiana statusu zlecenia odebrana z IBKR (Backend).
 */
struct OrderStatusEvent {
    std::string orderRef;
    // Jedna z wartości statusów zlecenia w bazie (sent, accepted, working,
    // partially_filled, filled, cancelled, rejected, unknown, comm_error).
    std::string status;
    // Surowy status z IBKR (np. Submitted) – do dziennika.
    std::string ibStatus;
    bool hasFilledQuantity = false;
    double filledQuantity = 0.0;
    std::int64_t permId = 0;
    std::string error;
    // true przy pierwszym potwierdzeniu wysyłki.
    bool markSubmitted = false;
};

/**
 * Pojedyncza realizacja (także częściowa) odebrana z IBKR.
 */
struct ExecutionEvent {
    std::string orderRef;
    std::string execId;
    int ibOrderId = 0;
    std::string side;
    double quantity = 0.0;
    double price = 0.0;
    std::int64_t executedAtUtcMs = 0;
};

/**
 * Prowizja przypisana do realizacji.
 */
struct CommissionEvent {
    std::string execId;
    double commission = 0.0;
    std::string currency;
};

/**
 * Zlecenie z bazy, którego stan trzeba uzgodnić z IBKR.
 */
struct UnresolvedOrder {
    std::uint64_t id = 0;
    std::uint64_t proposalId = 0;
    std::string orderRef;
    std::string status;
    int entryOrderId = 0;
    std::int64_t ageSeconds = 0;
};

/**
 * Odbiorca zdarzeń z IBKR. Metody są wywoływane z wątku odbioru komunikatów,
 * więc implementacje muszą być szybkie i nie mogą blokować na sieci.
 */
class OrderEventSink {
public:
    virtual ~OrderEventSink() = default;
    virtual void onOrderStatus(const OrderStatusEvent& event) = 0;
    virtual void onExecution(const ExecutionEvent& event) = 0;
    virtual void onCommission(const CommissionEvent& event) = 0;
    /**
     * Zgłasza koniec uzgadniania po (ponownym) połączeniu.
     * @param seenOrderRefs Referencje zleceń widocznych w IBKR (otwarte lub
     *        z realizacjami).
     */
    virtual void onReconciliationFinished(
        const std::set<std::string>& seenOrderRefs) = 0;
    /** Informacja dla użytkownika o potwierdzonym zdarzeniu (np. realizacji). */
    virtual void onUserNotice(const std::string& text) = 0;
};
