#include "IBKRTradingEngine.h"

#include "ErrorLogger.h"
#include "OrderSizing.h"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <ctime>
#include <exception>

// Backend
namespace {

constexpr int contractDetailsBaseRequestId = 9501;
constexpr int usdPlnRequestId = 9601;
constexpr int eurPlnRequestId = 9602;
constexpr int executionsRequestId = 9701;
constexpr auto submitPickupTimeout = std::chrono::seconds(8);
constexpr std::int64_t fxRateMaximumAgeMs = 10 * 60 * 1000;
const std::string ownOrderRefPrefix = "GD-";

/** Aktualny czas UTC w milisekundach. */
std::int64_t nowUtcMs() {
    return std::chrono::duration_cast<std::chrono::milliseconds>(
               std::chrono::system_clock::now().time_since_epoch())
        .count();
}

/** Zamienia Decimal IBKR na double; wartość „nieustawiona” daje 0. */
double decimalValue(Decimal value) {
    const double converted = DecimalFunctions::decimalToDouble(value);
    if (!std::isfinite(converted) || converted < 0.0 || converted > 1e12) {
        return 0.0;
    }
    return converted;
}

/**
 * Zamienia czas realizacji IBKR („yyyymmdd hh:mm:ss [strefa]”) na UTC ms.
 * Strefy UTC/GMT są rozpoznawane; inne traktujemy jako czas lokalny
 * komputera (domyślna strefa logowania TWS/Gateway). Przy błędzie parsowania
 * zwraca czas bieżący, aby realizacja nie została zgubiona.
 */
std::int64_t parseExecutionTimeMs(const std::string& text) {
    int year = 0, month = 0, day = 0, hour = 0, minute = 0, second = 0;
    if (std::sscanf(
            text.c_str(), "%4d%2d%2d %2d:%2d:%2d", &year, &month, &day,
            &hour, &minute, &second) != 6) {
        return nowUtcMs();
    }
    std::tm parts{};
    parts.tm_year = year - 1900;
    parts.tm_mon = month - 1;
    parts.tm_mday = day;
    parts.tm_hour = hour;
    parts.tm_min = minute;
    parts.tm_sec = second;
    parts.tm_isdst = -1;
    const bool isUtc = text.find("UTC") != std::string::npos ||
        text.find("GMT") != std::string::npos;
    const std::time_t seconds = isUtc ? _mkgmtime(&parts) : std::mktime(&parts);
    if (seconds == static_cast<std::time_t>(-1)) {
        return nowUtcMs();
    }
    return static_cast<std::int64_t>(seconds) * 1000;
}

/** Odwrotna strona transakcji dla zleceń zamykających (TP/SL). */
const char* oppositeAction(const char* action) {
    return std::string(action) == "BUY" ? "SELL" : "BUY";
}

/**
 * Czy błąd IBKR o danym kodzie oznacza odrzucenie zlecenia.
 * Lista jest zawężona celowo: „odrzucone” jest stanem końcowym, więc błędnie
 * oznaczone żywe zlecenie zniknęłoby z uzgadniania.
 * Kod 321 to błąd walidacji, m.in. włączone „Read-Only API” w IB Gateway.
 */
bool isOrderRejectionCode(int code) {
    return (code >= 100 && code <= 160) || code == 200 || code == 201 ||
        code == 203 || code == 321 || code == 10318;
}

/**
 * Czy kod to błąd następczy po odrzuceniu zlecenia nadrzędnego: 135 (brak
 * zlecenia rodzica) lub ten sam 10318 zgłoszony dla zleceń TP/SL.
 */
bool isFollowUpOfRejectedParent(int code) {
    return code == 135 || code == 10318;
}

/** Zrozumiały komunikat dla użytkownika; kody bez tłumaczenia zostają surowe. */
std::string describeOrderError(
    int code, const std::string& orderRef, const std::string& raw) {
    if (code == 10318) {
        return "Zlecenie " + orderRef +
            " odrzucone przez IBKR (kod 10318): ten instrument nie "
            "obsługuje ilości ułamkowych. Żadne zlecenie nie zostało "
            "przyjęte ani wykonane.";
    }
    return "Zlecenie " + orderRef + ": " + raw;
}

} // namespace

IBKRTradingEngine::IBKRTradingEngine(
    OrderEventSink& sink, ContractFactory contractFactory,
    std::vector<std::string> tradableProducts, MidLookup midLookup)
    : sink_(sink),
      contractFactory_(std::move(contractFactory)),
      products_(std::move(tradableProducts)),
      midLookup_(std::move(midLookup)) {}

void IBKRTradingEngine::onConnected(EClientSocket& client) {
    {
        const std::lock_guard<std::mutex> lock(mutex_);
        seenOrderRefs_.clear();
        openOrdersEnded_ = false;
        executionsEnded_ = false;
        reconciliationReported_ = false;
    }
    for (std::size_t index = 0; index < products_.size(); ++index) {
        Contract contract;
        if (contractFactory_ && contractFactory_(products_[index], contract)) {
            client.reqContractDetails(
                contractDetailsBaseRequestId + static_cast<int>(index),
                contract);
        }
    }
    const auto requestPair = [&client](int requestId, const char* base) {
        Contract contract;
        contract.symbol = base;
        contract.secType = "CASH";
        contract.exchange = "IDEALPRO";
        contract.currency = "PLN";
        client.reqMarketDataType(1);
        client.reqMktData(
            requestId, contract, "", false, false, TagValueListSPtr());
    };
    requestPair(usdPlnRequestId, "USD");
    requestPair(eurPlnRequestId, "EUR");
    // Uzgadnianie: widoczne zlecenia i dzisiejsze realizacje po (ponownym)
    // połączeniu, niezależnie od tego, co zapisano lokalnie.
    client.reqAllOpenOrders();
    client.reqExecutions(executionsRequestId, ExecutionFilter());
    connected_.store(true);
    ErrorLogger::warning("Silnik zleceń IBKR: sesja uruchomiona.");
}

void IBKRTradingEngine::onDisconnected() {
    connected_.store(false);
    std::deque<std::shared_ptr<SubmitCommand>> orphaned;
    {
        const std::lock_guard<std::mutex> lock(commandMutex_);
        orphaned.swap(commands_);
    }
    for (const auto& command : orphaned) {
        const std::lock_guard<std::mutex> lock(command->mutex);
        if (command->state == SubmitCommand::State::Pending) {
            command->state = SubmitCommand::State::Finished;
            command->succeeded = false;
            command->error = "Połączenie z IB Gateway zostało zamknięte.";
        }
        command->done.notify_all();
    }
}

void IBKRTradingEngine::pump(EClientSocket& client) {
    while (true) {
        std::shared_ptr<SubmitCommand> command;
        {
            const std::lock_guard<std::mutex> lock(commandMutex_);
            if (commands_.empty()) {
                return;
            }
            command = commands_.front();
            commands_.pop_front();
        }
        {
            const std::lock_guard<std::mutex> lock(command->mutex);
            // Polecenie porzucone przez czekającego (timeout) nie może już
            // zostać wysłane – użytkownik dostał odmowę.
            if (command->state != SubmitCommand::State::Pending) {
                continue;
            }
            command->state = SubmitCommand::State::Running;
        }
        sendBracket(client, *command);
        {
            const std::lock_guard<std::mutex> lock(command->mutex);
            command->state = SubmitCommand::State::Finished;
        }
        command->done.notify_all();
    }
}

void IBKRTradingEngine::sendBracket(
    EClientSocket& client, SubmitCommand& command) {
    const BracketOrderRequest& request = command.request;
    if (!client.isConnected()) {
        command.error = "Brak połączenia z IB Gateway.";
        return;
    }
    Contract contract;
    if (!contractFactory_ || !contractFactory_(request.product, contract)) {
        command.error = "Nieobsługiwany instrument: " + request.product;
        return;
    }
    const char* entryAction =
        request.direction == TradeDirection::Long ? "BUY" : "SELL";
    const auto buildOrder =
        [&](int id, const char* action, const char* type, const char* tif,
            int parentId, bool transmit) {
            Order order;
            order.orderId = id;
            order.action = action;
            order.orderType = type;
            order.tif = tif;
            order.totalQuantity = DecimalFunctions::doubleToDecimal(request.quantity);
            order.orderRef = request.orderRef;
            order.account = request.accountId;
            order.parentId = parentId;
            order.transmit = transmit;
            order.outsideRth = false;
            return order;
        };
    Order entry = buildOrder(
        request.ids.entry, entryAction, "LMT", "DAY", 0, false);
    entry.lmtPrice = request.entryLimit;
    Order takeProfit = buildOrder(
        request.ids.takeProfit, oppositeAction(entryAction), "LMT", "GTC",
        request.ids.entry, false);
    takeProfit.lmtPrice = request.takeProfit;
    Order stopLoss = buildOrder(
        request.ids.stopLoss, oppositeAction(entryAction), "STP", "GTC",
        request.ids.entry, true);
    stopLoss.auxPrice = request.stopLoss;

    {
        // Mapowanie zapisujemy PRZED wysyłką, aby pierwszy callback IBKR
        // został przypisany do właściwego zlecenia.
        const std::lock_guard<std::mutex> lock(mutex_);
        refByOrderId_[request.ids.entry] = request.orderRef;
        refByOrderId_[request.ids.takeProfit] = request.orderRef;
        refByOrderId_[request.ids.stopLoss] = request.orderRef;
        entryOrderIds_.insert(request.ids.entry);
    }
    try {
        // Rodzic i TP nie są transmitowane do czasu wysłania SL (transmit=true),
        // więc bracket trafia do IBKR atomowo.
        client.placeOrder(request.ids.entry, contract, entry);
        client.placeOrder(request.ids.takeProfit, contract, takeProfit);
        client.placeOrder(request.ids.stopLoss, contract, stopLoss);
    } catch (const std::exception& exception) {
        command.error = std::string("Wyjątek podczas wysyłania: ") +
            exception.what();
        return;
    }
    ErrorLogger::warning(
        "Silnik zleceń IBKR: wysłano bracket " + request.orderRef + " (" +
        request.product + ", " + entryAction + " " +
        OrderSizing::formatNumber(request.quantity, 4) + " @ " +
        OrderSizing::formatNumber(request.entryLimit, 6) + ", TP " +
        OrderSizing::formatNumber(request.takeProfit, 6) + ", SL " +
        OrderSizing::formatNumber(request.stopLoss, 6) + ").");
    command.succeeded = true;
}

void IBKRTradingEngine::onNextValidId(int orderId) {
    const std::lock_guard<std::mutex> lock(mutex_);
    nextOrderId_ = std::max(nextOrderId_, orderId);
}

void IBKRTradingEngine::onManagedAccounts(const std::string& accountsList) {
    // Środowisko PAPER rozpoznajemy po prefiksie „DU” KAŻDEGO konta; mieszane
    // listy kont traktujemy jako nieznane, więc zlecenia zostaną zablokowane.
    std::vector<std::string> accounts;
    std::size_t start = 0;
    while (start <= accountsList.size()) {
        std::size_t end = accountsList.find(',', start);
        if (end == std::string::npos) {
            end = accountsList.size();
        }
        const std::string account = accountsList.substr(start, end - start);
        if (!account.empty()) {
            accounts.push_back(account);
        }
        start = end + 1;
    }
    TradingEnvironment environment = TradingEnvironment::Unknown;
    if (accounts.size() == 1) {
        environment = accounts[0].rfind("DU", 0) == 0
            ? TradingEnvironment::Paper
            : TradingEnvironment::Live;
    }
    const std::lock_guard<std::mutex> lock(mutex_);
    accountId_ = accounts.empty() ? "" : accounts[0];
    environment_ = environment;
}

void IBKRTradingEngine::onContractDetails(
    int requestId, const ContractDetails& details) {
    const int index = requestId - contractDetailsBaseRequestId;
    if (index < 0 || index >= static_cast<int>(products_.size())) {
        return;
    }
    ContractSpec spec;
    spec.known = true;
    spec.currency = details.contract.currency;
    spec.minTick = details.minTick;
    spec.minimumSize = decimalValue(details.minSize);
    spec.sizeIncrement = decimalValue(details.sizeIncrement);
    // Ułamki tylko dla kryptowalut; dla FX (np. EUR/USD) IBKR zwraca krok
    // 0,01, a mimo to odrzuca ułamkową ilość kodem 10318.
    spec.fractionalAllowed = details.contract.secType == "CRYPTO";
    ErrorLogger::warning(
        "Silnik zleceń IBKR: kontrakt " +
        products_[static_cast<std::size_t>(index)] + " typ=" +
        details.contract.secType + " minSize=" +
        std::to_string(spec.minimumSize) + " sizeIncrement=" +
        std::to_string(spec.sizeIncrement) + " ułamki=" +
        (spec.fractionalAllowed ? "tak" : "nie"));
    spec.multiplier = 1.0;
    if (!details.contract.multiplier.empty()) {
        try {
            const double multiplier = std::stod(details.contract.multiplier);
            if (multiplier > 0.0) {
                spec.multiplier = multiplier;
            }
        } catch (const std::exception&) {
            // Nieczytelny mnożnik zostawia 1.0; sizing i tak wymaga zgodnej
            // ceny, a IBKR odrzuci zlecenie o błędnej wielkości.
        }
    }
    const std::lock_guard<std::mutex> lock(mutex_);
    specs_.emplace(products_[static_cast<std::size_t>(index)], spec);
}

std::string IBKRTradingEngine::refForOrderId(int orderId) const {
    const std::lock_guard<std::mutex> lock(mutex_);
    const auto found = refByOrderId_.find(orderId);
    return found == refByOrderId_.end() ? std::string() : found->second;
}

bool IBKRTradingEngine::isOwnOrderRef(const std::string& orderRef) const {
    return orderRef.rfind(ownOrderRefPrefix, 0) == 0;
}

void IBKRTradingEngine::emitStatus(
    const std::string& orderRef, const std::string& ibStatus, double filled,
    double remaining, long long permId) {
    std::string status;
    if (ibStatus == "PendingSubmit" || ibStatus == "ApiPending") {
        status = "sent";
    } else if (ibStatus == "PreSubmitted") {
        status = "accepted";
    } else if (ibStatus == "Submitted") {
        status = (filled > 0.0 && remaining > 0.0) ? "partially_filled"
                                                   : "working";
    } else if (ibStatus == "Filled") {
        status = "filled";
    } else if (ibStatus == "Cancelled" || ibStatus == "ApiCancelled") {
        status = "cancelled";
    } else if (ibStatus == "Inactive") {
        status = "rejected";
    } else {
        return;
    }
    OrderStatusEvent event;
    event.orderRef = orderRef;
    event.status = status;
    event.ibStatus = ibStatus;
    event.hasFilledQuantity = true;
    event.filledQuantity = filled;
    event.permId = permId;
    event.markSubmitted = status != "rejected";
    sink_.onOrderStatus(event);
    if (status == "rejected" || status == "cancelled") {
        sink_.onUserNotice(
            "IBKR: zlecenie " + orderRef + " ma status " + ibStatus + ".");
    }
}

void IBKRTradingEngine::onOrderStatus(
    int orderId, const std::string& status, Decimal filled, Decimal remaining,
    long long permId, int parentId) {
    const std::string orderRef = refForOrderId(orderId);
    if (orderRef.empty() || parentId != 0) {
        // Zlecenia zabezpieczające (TP/SL) nie zmieniają statusu wejścia;
        // ich skutek widać w realizacjach.
        return;
    }
    emitStatus(
        orderRef, status, decimalValue(filled), decimalValue(remaining),
        permId);
}

void IBKRTradingEngine::onOpenOrder(
    int orderId, const Contract& contract, const Order& order) {
    static_cast<void>(contract);
    if (!isOwnOrderRef(order.orderRef)) {
        return;
    }
    const std::lock_guard<std::mutex> lock(mutex_);
    refByOrderId_[orderId] = order.orderRef;
    if (order.parentId == 0) {
        entryOrderIds_.insert(orderId);
    }
    seenOrderRefs_.insert(order.orderRef);
}

void IBKRTradingEngine::onOpenOrderEnd() {
    std::set<std::string> seen;
    {
        const std::lock_guard<std::mutex> lock(mutex_);
        openOrdersEnded_ = true;
        if (!executionsEnded_ || reconciliationReported_) {
            return;
        }
        reconciliationReported_ = true;
        seen = seenOrderRefs_;
    }
    sink_.onReconciliationFinished(seen);
}

void IBKRTradingEngine::onExecDetails(
    int requestId, const Contract& contract, const Execution& execution) {
    static_cast<void>(contract);
    std::string orderRef = execution.orderRef;
    if (orderRef.empty()) {
        orderRef = refForOrderId(execution.orderId);
    }
    if (!isOwnOrderRef(orderRef)) {
        return;
    }
    const double quantity = decimalValue(execution.shares);
    if (quantity <= 0.0 || !(execution.price > 0.0) ||
        execution.execId.empty()) {
        ErrorLogger::warning(
            "Silnik zleceń IBKR: pominięto niepełną realizację " +
            execution.execId + ".");
        return;
    }
    {
        const std::lock_guard<std::mutex> lock(mutex_);
        seenOrderRefs_.insert(orderRef);
        refByOrderId_.emplace(execution.orderId, orderRef);
    }
    // requestId == -1 oznacza realizację na żywo; inne wartości to odtworzenie
    // historii po połączeniu, o którym nie powiadamiamy ponownie.
    const bool live = requestId != executionsRequestId;
    ExecutionEvent event;
    event.orderRef = orderRef;
    event.execId = execution.execId;
    event.ibOrderId = execution.orderId;
    event.side = execution.side == "BOT" ? "BUY" : "SELL";
    event.quantity = quantity;
    event.price = execution.price;
    event.executedAtUtcMs =
        live ? nowUtcMs() : parseExecutionTimeMs(execution.time);
    sink_.onExecution(event);
    if (live) {
        sink_.onUserNotice(
            "IBKR potwierdził realizację: " + event.side + " " +
            OrderSizing::formatNumber(quantity, 4) + " po " +
            OrderSizing::formatNumber(execution.price, 6) + " (zlecenie " +
            orderRef + ").");
    }
}

void IBKRTradingEngine::onExecDetailsEnd() {
    std::set<std::string> seen;
    {
        const std::lock_guard<std::mutex> lock(mutex_);
        executionsEnded_ = true;
        if (!openOrdersEnded_ || reconciliationReported_) {
            return;
        }
        reconciliationReported_ = true;
        seen = seenOrderRefs_;
    }
    sink_.onReconciliationFinished(seen);
}

void IBKRTradingEngine::onCommission(const CommissionAndFeesReport& report) {
    const double commission = report.commissionAndFees;
    if (report.execId.empty() || !std::isfinite(commission) ||
        commission < 0.0 || commission > 1e12) {
        return;
    }
    CommissionEvent event;
    event.execId = report.execId;
    event.commission = commission;
    event.currency = report.currency.empty() ? "USD" : report.currency;
    sink_.onCommission(event);
}

void IBKRTradingEngine::onError(
    int id, int errorCode, const std::string& errorString) {
    if (id <= 0) {
        return;
    }
    const std::string orderRef = refForOrderId(id);
    if (orderRef.empty()) {
        return;
    }
    const std::string text =
        "IBKR (kod " + std::to_string(errorCode) + "): " + errorString;
    ErrorLogger::warning(
        "Silnik zleceń IBKR: " + orderRef + " id=" + std::to_string(id) +
        " " + text);
    if (errorCode == 202 || errorCode == 399 || errorCode == 161 ||
        (errorCode >= 2100 && errorCode <= 2199)) {
        return;
    }
    bool isEntry = false;
    bool parentRejected = false;
    {
        const std::lock_guard<std::mutex> lock(mutex_);
        isEntry = entryOrderIds_.count(id) != 0;
        parentRejected = rejectedRefs_.count(orderRef) != 0;
    }
    // Zlecenia TP/SL zgłaszają błędy następcze po odrzuceniu wejścia;
    // użytkownik dostaje wtedy tylko jeden komunikat (od zlecenia wejścia).
    if (!isEntry && parentRejected && isFollowUpOfRejectedParent(errorCode)) {
        return;
    }
    if (isEntry && isOrderRejectionCode(errorCode)) {
        {
            const std::lock_guard<std::mutex> lock(mutex_);
            rejectedRefs_.insert(orderRef);
        }
        OrderStatusEvent event;
        event.orderRef = orderRef;
        event.status = "rejected";
        event.ibStatus = "Rejected";
        event.error = text;
        sink_.onOrderStatus(event);
    }
    sink_.onUserNotice(describeOrderError(errorCode, orderRef, text));
}

bool IBKRTradingEngine::onTickPrice(
    int requestId, TickType tickType, double price) {
    if (requestId != usdPlnRequestId && requestId != eurPlnRequestId) {
        return false;
    }
    if (!std::isfinite(price) || price <= 0.0) {
        return true;
    }
    const bool isBid = tickType == BID || tickType == DELAYED_BID;
    const bool isAsk = tickType == ASK || tickType == DELAYED_ASK;
    if (!isBid && !isAsk) {
        return true;
    }
    const std::lock_guard<std::mutex> lock(mutex_);
    FxRate& rate = fxByRequestId_[requestId];
    (isBid ? rate.bid : rate.ask) = price;
    rate.receivedAtUtcMs = nowUtcMs();
    return true;
}

bool IBKRTradingEngine::isConnected() const { return connected_.load(); }

TradingEnvironment IBKRTradingEngine::environment() const {
    const std::lock_guard<std::mutex> lock(mutex_);
    return environment_;
}

std::string IBKRTradingEngine::accountId() const {
    const std::lock_guard<std::mutex> lock(mutex_);
    return accountId_;
}

ContractSpec IBKRTradingEngine::contractSpec(
    const std::string& product) const {
    const std::lock_guard<std::mutex> lock(mutex_);
    const auto found = specs_.find(product);
    return found == specs_.end() ? ContractSpec{} : found->second;
}

double IBKRTradingEngine::plnPerUnit(const std::string& currency) const {
    const MidPriceLookup lookup = [this](const std::string& pair) {
        int requestId = 0;
        if (pair == "USD/PLN") {
            requestId = usdPlnRequestId;
        } else if (pair == "EUR/PLN") {
            requestId = eurPlnRequestId;
        }
        if (requestId == 0) {
            return midLookup_ ? midLookup_(pair) : 0.0;
        }
        const std::lock_guard<std::mutex> lock(mutex_);
        const auto found = fxByRequestId_.find(requestId);
        if (found == fxByRequestId_.end() || found->second.bid <= 0.0 ||
            found->second.ask <= 0.0 ||
            nowUtcMs() - found->second.receivedAtUtcMs > fxRateMaximumAgeMs) {
            return 0.0;
        }
        return (found->second.bid + found->second.ask) / 2.0;
    };
    return OrderSizing::plnPerUnit(currency, lookup);
}

bool IBKRTradingEngine::reserveOrderIds(OrderIds& ids, std::string& error) {
    const std::lock_guard<std::mutex> lock(mutex_);
    if (!connected_.load() || nextOrderId_ <= 0) {
        error = "Brak identyfikatorów zleceń z IB Gateway.";
        return false;
    }
    ids.entry = nextOrderId_;
    ids.takeProfit = nextOrderId_ + 1;
    ids.stopLoss = nextOrderId_ + 2;
    nextOrderId_ += 3;
    return true;
}

bool IBKRTradingEngine::submitBracket(
    const BracketOrderRequest& request, std::string& error) {
    if (!connected_.load()) {
        error = "Brak połączenia z IB Gateway.";
        return false;
    }
    auto command = std::make_shared<SubmitCommand>();
    command->request = request;
    {
        const std::lock_guard<std::mutex> lock(commandMutex_);
        commands_.push_back(command);
    }
    std::unique_lock<std::mutex> lock(command->mutex);
    const bool pickedUp = command->done.wait_for(
        lock, submitPickupTimeout,
        [&command] { return command->state != SubmitCommand::State::Pending; });
    if (!pickedUp) {
        // Wątek połączenia nie podjął polecenia: oznaczamy je jako porzucone,
        // więc na pewno nie zostanie wysłane po zwróceniu odmowy.
        command->state = SubmitCommand::State::Abandoned;
        error = "Wątek połączenia IBKR nie odpowiedział; zlecenia nie wysłano.";
        return false;
    }
    command->done.wait(lock, [&command] {
        return command->state == SubmitCommand::State::Finished;
    });
    if (!command->succeeded) {
        error = command->error.empty() ? "Nie wysłano zlecenia." : command->error;
    }
    return command->succeeded;
}
