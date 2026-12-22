#include "OrderEventRecorder.h"

#include "RealTradingClient.h"

namespace {

// Odstęp między ponowieniami zapisu i limity prób. Prowizja dostaje mniej
// prób, bo 404 oznacza zwykle tylko, że realizacja nie została jeszcze zapisana.
constexpr std::chrono::seconds retryDelay{5};
constexpr int statusAttempts = 120;
constexpr int commissionAttempts = 24;
// Zlecenie młodsze niż tyle sekund nie jest uzgadniane jako „nieznane”.
constexpr std::int64_t reconcileMinimumAgeSeconds = 30;

} // namespace

OrderEventRecorder::OrderEventRecorder(NoticeCallback noticeCallback)
    : noticeCallback_(std::move(noticeCallback)) {}

OrderEventRecorder::~OrderEventRecorder() { stop(); }

void OrderEventRecorder::start() {
    if (worker_.joinable()) {
        return;
    }
    stopping_ = false;
    worker_ = std::thread([this] { run(); });
}

void OrderEventRecorder::stop() {
    stopping_ = true;
    wake_.notify_all();
    if (worker_.joinable()) {
        worker_.join();
    }
}

void OrderEventRecorder::enqueue(
    std::function<bool(std::string&)> action, const std::string& description,
    int attempts) {
    Job job;
    job.action = std::move(action);
    job.description = description;
    job.attemptsLeft = attempts;
    job.notBefore = std::chrono::steady_clock::now();
    {
        std::lock_guard<std::mutex> lock(mutex_);
        jobs_.push_back(std::move(job));
    }
    wake_.notify_one();
}

void OrderEventRecorder::onOrderStatus(const OrderStatusEvent& event) {
    enqueue(
        [event](std::string& error) {
            if (!RealTradingClient::updateOrderStatus(event, error)) {
                return false;
            }
            std::string ignored;
            RealTradingClient::recordEvent(
                "ibkr_order_status",
                event.orderRef + " " + event.ibStatus + " -> " +
                    event.status + (event.error.empty() ? "" : ": " + event.error),
                0, ignored);
            return true;
        },
        "status " + event.orderRef, statusAttempts);
}

void OrderEventRecorder::onExecution(const ExecutionEvent& event) {
    enqueue(
        [event](std::string& error) {
            return RealTradingClient::addExecution(event, error);
        },
        "realizacja " + event.execId, statusAttempts);
}

void OrderEventRecorder::onCommission(const CommissionEvent& event) {
    enqueue(
        [event](std::string& error) {
            return RealTradingClient::setCommission(event, error);
        },
        "prowizja " + event.execId, commissionAttempts);
}

void OrderEventRecorder::onReconciliationFinished(
    const std::set<std::string>& seenOrderRefs) {
    enqueue(
        [this, seenOrderRefs](std::string& error) {
            std::vector<UnresolvedOrder> orders;
            if (!RealTradingClient::fetchUnresolvedOrders(orders, error)) {
                return false;
            }
            for (const UnresolvedOrder& order : orders) {
                if (seenOrderRefs.count(order.orderRef) != 0 ||
                    order.status == "unknown" ||
                    order.ageSeconds < reconcileMinimumAgeSeconds) {
                    continue;
                }
                // Zlecenia nie widać w IBKR, ale nie wolno zakładać, że go
                // nie ma – oznaczamy „nieznane” i NIE wysyłamy ponownie.
                OrderStatusEvent event;
                event.orderRef = order.orderRef;
                event.status = "unknown";
                event.error =
                    "Po ponownym połączeniu IBKR nie zgłosił tego zlecenia.";
                std::string statusError;
                RealTradingClient::updateOrderStatus(event, statusError);
                std::string eventError;
                RealTradingClient::recordEvent(
                    "reconcile_unknown", order.orderRef, order.proposalId,
                    eventError);
                if (noticeCallback_) {
                    noticeCallback_(
                        "Zlecenie " + order.orderRef +
                        " ma nieznany stan – sprawdź je w IBKR. "
                        "Program nie wyśle go ponownie.");
                }
            }
            return true;
        },
        "uzgadnianie", commissionAttempts);
}

void OrderEventRecorder::onUserNotice(const std::string& text) {
    if (noticeCallback_) {
        noticeCallback_(text);
    }
}

void OrderEventRecorder::run() {
    while (!stopping_) {
        Job job;
        {
            std::unique_lock<std::mutex> lock(mutex_);
            // Czekamy na zadanie, które może już być wykonane.
            wake_.wait_for(lock, std::chrono::seconds(1), [this] {
                return stopping_.load() || !jobs_.empty();
            });
            if (stopping_ || jobs_.empty()) {
                continue;
            }
            const auto now = std::chrono::steady_clock::now();
            auto ready = jobs_.begin();
            while (ready != jobs_.end() && ready->notBefore > now) {
                ++ready;
            }
            if (ready == jobs_.end()) {
                continue;
            }
            job = std::move(*ready);
            jobs_.erase(ready);
        }
        std::string error;
        bool succeeded = false;
        try {
            succeeded = job.action(error);
        } catch (const std::exception& exception) {
            // Wyjątek w jednym zadaniu nie może zabić wątku zapisu i
            // zatrzymać rejestrowania pozostałych zdarzeń.
            error = exception.what();
        }
        if (!succeeded && --job.attemptsLeft > 0) {
            job.notBefore = std::chrono::steady_clock::now() + retryDelay;
            std::lock_guard<std::mutex> lock(mutex_);
            jobs_.push_back(std::move(job));
        }
    }
}
