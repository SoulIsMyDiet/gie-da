#pragma once

#include "OrderEvents.h"

#include <atomic>
#include <chrono>
#include <condition_variable>
#include <deque>
#include <functional>
#include <mutex>
#include <set>
#include <string>
#include <thread>

/**
 * Rejestrator zdarzeń IBKR (Backend).
 * Odbiera zdarzenia z wątku komunikatów IBKR, a zapis do lokalnego API robi
 * na własnym wątku z ponawianiem. Dzięki temu chwilowy brak API nie gubi
 * statusów ani realizacji, a wątek IBKR nigdy nie czeka na sieć.
 */
class OrderEventRecorder : public OrderEventSink {
public:
    using NoticeCallback = std::function<void(const std::string&)>;

    /**
     * @param noticeCallback Wywoływany (z wątku rejestratora) z tekstem dla
     *        użytkownika, np. po potwierdzonej realizacji. Może być pusty.
     */
    explicit OrderEventRecorder(NoticeCallback noticeCallback);
    ~OrderEventRecorder() override;

    OrderEventRecorder(const OrderEventRecorder&) = delete;
    OrderEventRecorder& operator=(const OrderEventRecorder&) = delete;

    /** Uruchamia wątek zapisu. */
    void start();
    /** Zatrzymuje wątek; niezapisane zadania są porzucane (są w IBKR). */
    void stop();

    void onOrderStatus(const OrderStatusEvent& event) override;
    void onExecution(const ExecutionEvent& event) override;
    void onCommission(const CommissionEvent& event) override;
    void onReconciliationFinished(
        const std::set<std::string>& seenOrderRefs) override;
    void onUserNotice(const std::string& text) override;

private:
    struct Job {
        std::function<bool(std::string&)> action;
        std::string description;
        int attemptsLeft = 0;
        std::chrono::steady_clock::time_point notBefore;
    };

    void enqueue(
        std::function<bool(std::string&)> action,
        const std::string& description, int attempts);
    void run();
    
    std::mutex mutex_;
    std::condition_variable wake_;
    std::deque<Job> jobs_;
    std::thread worker_;
    std::atomic<bool> stopping_{false};
    NoticeCallback noticeCallback_;
};
