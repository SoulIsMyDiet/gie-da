#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <winhttp.h>

#include "RealTradingClient.h"
#include "ComparisonCodec.h"
#include "RealTradeFilterCodec.h"
#include "OrderSizing.h"
#include "RealTradeProposalCodec.h"

#include <string_view>

namespace {

constexpr wchar_t apiHost[] = L"127.0.0.1";
constexpr INTERNET_PORT apiPort = 8000;
constexpr DWORD requestTimeoutMs = 5000;
constexpr std::size_t maximumResponseBytes = 1024 * 1024;

/**
 * Zamyka uchwyt WinHTTP po wyjściu z zakresu (zapobiega wyciekom uchwytów).
 */
struct HttpHandle {
    HINTERNET value;
    explicit HttpHandle(HINTERNET handle) : value(handle) {}
    ~HttpHandle() {
        if (value != nullptr) {
            WinHttpCloseHandle(value);
        }
    }
    HttpHandle(const HttpHandle&) = delete;
    HttpHandle& operator=(const HttpHandle&) = delete;
};

/**
 * Wysyła żądanie do lokalnego API i odczytuje odpowiedź.
 * @param method Metoda HTTP (GET, POST, PUT).
 * @param path Ścieżka endpointu.
 * @param body Treść JSON (pusta dla GET).
 * @param status Otrzymuje kod HTTP odpowiedzi.
 * @param response Otrzymuje treść odpowiedzi.
 * @param error Otrzymuje opis błędu transportu.
 * @return true, jeśli odpowiedź została w całości odczytana.
 */
bool sendRequest(
    const wchar_t* method, const std::wstring& path, const std::string& body,
    DWORD& status, std::string& response, std::string& error) {
    HttpHandle session{WinHttpOpen(
        L"gie-da/1.0", WINHTTP_ACCESS_TYPE_NO_PROXY,
        WINHTTP_NO_PROXY_NAME, WINHTTP_NO_PROXY_BYPASS, 0)};
    if (session.value == nullptr) {
        error = "Nie udało się rozpocząć żądania do lokalnego API.";
        return false;
    }
    WinHttpSetTimeouts(
        session.value, requestTimeoutMs, requestTimeoutMs,
        requestTimeoutMs, requestTimeoutMs);
    HttpHandle connection{
        WinHttpConnect(session.value, apiHost, apiPort, 0)};
    if (connection.value == nullptr) {
        error = "Nie można połączyć się z lokalnym API bazy danych.";
        return false;
    }
    HttpHandle request{WinHttpOpenRequest(
        connection.value, method, path.c_str(), nullptr,
        WINHTTP_NO_REFERER, WINHTTP_DEFAULT_ACCEPT_TYPES, 0)};
    if (request.value == nullptr) {
        error = "Nie udało się utworzyć żądania do lokalnego API.";
        return false;
    }
    constexpr wchar_t headers[] = L"Content-Type: application/json\r\n";
    if (!WinHttpSendRequest(
            request.value, headers, static_cast<DWORD>(-1L),
            body.empty() ? WINHTTP_NO_REQUEST_DATA
                         : const_cast<char*>(body.data()),
            static_cast<DWORD>(body.size()),
            static_cast<DWORD>(body.size()), 0) ||
        !WinHttpReceiveResponse(request.value, nullptr)) {
        error = "Lokalne API nie odpowiedziało na żądanie.";
        return false;
    }
    DWORD statusSize = sizeof(status);
    if (!WinHttpQueryHeaders(
            request.value,
            WINHTTP_QUERY_STATUS_CODE | WINHTTP_QUERY_FLAG_NUMBER,
            WINHTTP_HEADER_NAME_BY_INDEX, &status, &statusSize,
            WINHTTP_NO_HEADER_INDEX)) {
        error = "Nie udało się odczytać kodu odpowiedzi lokalnego API.";
        return false;
    }
    response.clear();
    while (true) {
        DWORD available = 0;
        if (!WinHttpQueryDataAvailable(request.value, &available)) {
            error = "Nie udało się odczytać odpowiedzi lokalnego API.";
            return false;
        }
        if (available == 0) {
            return true;
        }
        if (response.size() + available > maximumResponseBytes) {
            error = "Odpowiedź lokalnego API przekroczyła dozwolony rozmiar.";
            return false;
        }
        const std::size_t previousSize = response.size();
        response.resize(previousSize + available);
        DWORD read = 0;
        if (!WinHttpReadData(
                request.value, response.data() + previousSize, available,
                &read)) {
            error = "Nie udało się odczytać odpowiedzi lokalnego API.";
            return false;
        }
        response.resize(previousSize + read);
        if (read == 0) {
            return true;
        }
    }
}

/**
 * Wykonuje żądanie i zamienia kod HTTP inny niż oczekiwany na czytelny błąd.
 * Komunikat API (np. „nazwa zajęta”) jest przekazywany użytkownikowi.
 */
bool callApi(
    const wchar_t* method, const std::wstring& path, const std::string& body,
    DWORD expectedStatus, std::string& response, std::string& error) {
    DWORD status = 0;
    if (!sendRequest(method, path, body, status, response, error)) {
        return false;
    }
    if (status == expectedStatus) {
        return true;
    }
    const std::string detail = RealTradeFilterCodec::extractErrorDetail(response);
    error = detail.empty()
        ? "Lokalne API zwróciło HTTP " + std::to_string(status) + "."
        : detail;
    return false;
}

} // namespace

bool RealTradingClient::fetchFilters(
    std::vector<RealTradeFilter>& filters, std::string& error) {
    std::string response;
    if (!callApi(
            L"GET", L"/api/real-trading/filters/table", "", 200, response,
            error)) {
        return false;
    }
    return RealTradeFilterCodec::parseFilterTable(response, filters, error);
}

bool RealTradingClient::saveFilter(
    const RealTradeFilter& filter, std::string& error) {
    std::string response;
    const std::string body = RealTradeFilterCodec::buildFilterJson(filter);
    if (filter.id == 0) {
        return callApi(
            L"POST", L"/api/real-trading/filters", body, 201, response,
            error);
    }
    return callApi(
        L"PUT",
        L"/api/real-trading/filters/" + std::to_wstring(filter.id), body,
        200, response, error);
}

bool RealTradingClient::setFilterActive(
    std::uint64_t filterId, bool active, std::string& error) {
    std::string response;
    return callApi(
        L"POST",
        L"/api/real-trading/filters/" + std::to_wstring(filterId) +
            L"/active",
        active ? "{\"active\":true}" : "{\"active\":false}", 200, response,
        error);
}

bool RealTradingClient::fetchPendingProposals(
    std::vector<RealTradeProposal>& proposals, std::string& error) {
    std::string response;
    if (!callApi(
            L"GET", L"/api/real-trading/proposals/pending/table", "", 200,
            response, error)) {
        proposals.clear();
        return false;
    }
    return RealTradeProposalCodec::parseProposalTable(
        response, proposals, error);
}

bool RealTradingClient::markProposalPresented(
    std::uint64_t proposalId, std::string& error) {
    std::string response;
    return callApi(
        L"POST",
        L"/api/real-trading/proposals/" + std::to_wstring(proposalId) +
            L"/presented",
        "", 200, response, error);
}

bool RealTradingClient::declineProposal(
    std::uint64_t proposalId, const std::string& note, std::string& error) {
    std::string response;
    std::string body = "{\"note\":";
    if (note.empty()) {
        body += "null";
    } else {
        // Notatka jest budowana przez kodek JSON, aby znaki specjalne
        // nie zepsuły treści żądania.
        body += RealTradeFilterCodec::quoteJsonString(note);
    }
    body += "}";
    return callApi(
        L"POST",
        L"/api/real-trading/proposals/" + std::to_wstring(proposalId) +
            L"/decline",
        body, 200, response, error);
}

namespace {

/** Liczba jako literał JSON z 8 miejscami (bez zapisu wykładniczego). */
std::string jsonNumber(double value) {
    return OrderSizing::formatNumber(value, 8);
}

/** Pole tekstowe JSON: "klucz":"wartość". */
std::string jsonText(const std::string& key, const std::string& value) {
    return "\"" + key + "\":" + RealTradeFilterCodec::quoteJsonString(value);
}

/** Pole liczbowe JSON: "klucz":liczba. */
std::string jsonField(const std::string& key, double value) {
    return "\"" + key + "\":" + jsonNumber(value);
}

} // namespace

bool RealTradingClient::claimProposal(
    std::uint64_t proposalId, const std::string& amountPln,
    std::string& error) {
    std::string response;
    return callApi(
        L"POST",
        L"/api/real-trading/proposals/" + std::to_wstring(proposalId) +
            L"/claim",
        "{\"amount_pln\":" + amountPln + "}", 200, response, error);
}

bool RealTradingClient::finishProposal(
    std::uint64_t proposalId, bool ordered, const std::string& note,
    std::string& error) {
    std::string response;
    const std::string body = note.empty()
        ? "{\"note\":null}"
        : "{\"note\":" + RealTradeFilterCodec::quoteJsonString(
                             note.substr(0, 500)) + "}";
    return callApi(
        L"POST",
        L"/api/real-trading/proposals/" + std::to_wstring(proposalId) +
            L"/finish?ordered=" + (ordered ? L"true" : L"false"),
        body, 200, response, error);
}

bool RealTradingClient::createOrder(
    const NewOrderRecord& order, std::string& error) {
    std::string response;
    std::string body = "{";
    body += "\"proposal_id\":" + std::to_string(order.proposalId) + ",";
    body += jsonText("environment", order.environment) + ",";
    body += jsonText("account_id", order.accountId) + ",";
    body += jsonText("order_ref", order.orderRef) + ",";
    body += "\"entry_order_id\":" + std::to_string(order.ids.entry) + ",";
    body += "\"take_profit_order_id\":" +
        std::to_string(order.ids.takeProfit) + ",";
    body += "\"stop_loss_order_id\":" +
        std::to_string(order.ids.stopLoss) + ",";
    body += "\"amount_pln\":" + order.amountPln + ",";
    if (order.fxRateToPln > 0.0) {
        body += jsonField("fx_rate_to_pln", order.fxRateToPln) + ",";
    }
    body += jsonText("currency", order.currency) + ",";
    body += jsonField("quantity", order.quantity) + ",";
    if (order.plannedEntryPrice > 0.0) {
        body += jsonField("planned_entry_price", order.plannedEntryPrice) + ",";
    }
    if (order.contractMultiplier > 0.0) {
        body += jsonField("contract_multiplier", order.contractMultiplier) + ",";
    }
    body += jsonField("entry_limit_price", order.entryLimit) + ",";
    body += jsonField("take_profit_price", order.takeProfit) + ",";
    body += jsonField("stop_loss_price", order.stopLoss);
    if (order.quoteBid > 0.0) {
        body += "," + jsonField("quote_bid", order.quoteBid);
    }
    if (order.quoteAsk > 0.0) {
        body += "," + jsonField("quote_ask", order.quoteAsk);
    }
    if (order.quoteReceivedAtUtcMs > 0) {
        body += ",\"quote_received_at_ms\":" +
            std::to_string(order.quoteReceivedAtUtcMs);
    }
    body += "}";
    return callApi(
        L"POST", L"/api/real-trading/orders", body, 201, response, error);
}

bool RealTradingClient::updateOrderStatus(
    const OrderStatusEvent& event, std::string& error) {
    std::string response;
    std::string body = "{" + jsonText("order_ref", event.orderRef) + "," +
        jsonText("status", event.status);
    if (!event.ibStatus.empty()) {
        body += "," + jsonText("ib_status", event.ibStatus);
    }
    if (event.hasFilledQuantity) {
        body += "," + jsonField("filled_quantity", event.filledQuantity);
    }
    if (event.permId > 0) {
        body += ",\"perm_id\":" + std::to_string(event.permId);
    }
    if (!event.error.empty()) {
        body += "," + jsonText("error", event.error.substr(0, 500));
    }
    body += std::string(",\"mark_submitted\":") +
        (event.markSubmitted ? "true" : "false") + "}";
    return callApi(
        L"POST", L"/api/real-trading/orders/status", body, 200, response,
        error);
}

bool RealTradingClient::addExecution(
    const ExecutionEvent& event, std::string& error) {
    std::string response;
    std::string body = "{" + jsonText("order_ref", event.orderRef) + "," +
        jsonText("exec_id", event.execId) + "," +
        "\"ib_order_id\":" + std::to_string(event.ibOrderId) + "," +
        jsonText("side", event.side) + "," +
        jsonField("quantity", event.quantity) + "," +
        jsonField("price", event.price) + "," +
        "\"executed_at_ms\":" + std::to_string(event.executedAtUtcMs) + "}";
    return callApi(
        L"POST", L"/api/real-trading/orders/executions", body, 200, response,
        error);
}

bool RealTradingClient::setCommission(
    const CommissionEvent& event, std::string& error) {
    std::string response;
    const std::string body = "{" + jsonText("exec_id", event.execId) + "," +
        jsonField("commission", event.commission) + "," +
        jsonText("currency", event.currency) + "}";
    return callApi(
        L"POST", L"/api/real-trading/orders/commissions", body, 200,
        response, error);
}

bool RealTradingClient::fetchComparison(
    const ComparisonFilters& filters, ComparisonTable& table,
    std::string& error) {
    const std::string query = ComparisonCodec::buildQuery(filters);
    const std::wstring path(query.begin(), query.end());
    std::string response;
    if (!callApi(L"GET", path, "", 200, response, error)) {
        return false;
    }
    return ComparisonCodec::parse(response, table, error);
}

bool RealTradingClient::fetchUnresolvedOrders(
    std::vector<UnresolvedOrder>& orders, std::string& error) {
    orders.clear();
    std::string response;
    if (!callApi(
            L"GET", L"/api/real-trading/orders/unresolved/table", "", 200,
            response, error)) {
        return false;
    }
    std::size_t lineStart = 0;
    while (lineStart < response.size()) {
        std::size_t lineEnd = response.find('\n', lineStart);
        if (lineEnd == std::string::npos) {
            lineEnd = response.size();
        }
        std::string line = response.substr(lineStart, lineEnd - lineStart);
        lineStart = lineEnd + 1;
        if (!line.empty() && line.back() == '\r') {
            line.pop_back();
        }
        if (line.empty()) {
            continue;
        }
        std::vector<std::string> cells;
        std::size_t cellStart = 0;
        while (true) {
            const std::size_t tab = line.find('\t', cellStart);
            if (tab == std::string::npos) {
                cells.push_back(line.substr(cellStart));
                break;
            }
            cells.push_back(line.substr(cellStart, tab - cellStart));
            cellStart = tab + 1;
        }
        if (cells.size() < 6) {
            error = "Nieprawidłowy wiersz tabeli zleceń.";
            orders.clear();
            return false;
        }
        try {
            UnresolvedOrder order;
            order.id = std::stoull(cells[0]);
            order.proposalId = std::stoull(cells[1]);
            order.orderRef = cells[2];
            order.status = cells[3];
            order.entryOrderId = cells[4].empty() ? 0 : std::stoi(cells[4]);
            order.ageSeconds = cells[5].empty() ? 0 : std::stoll(cells[5]);
            orders.push_back(order);
        } catch (const std::exception&) {
            // Uszkodzona liczba w odpowiedzi: lepiej odrzucić całość niż
            // uzgadniać zlecenia na niepełnych danych.
            error = "Nieprawidłowa liczba w tabeli zleceń.";
            orders.clear();
            return false;
        }
    }
    return true;
}

bool RealTradingClient::recordEvent(
    const std::string& eventType, const std::string& details,
    std::uint64_t proposalId, std::string& error) {
    std::string response;
    std::string body = "{" + jsonText("event_type", eventType) + "," +
        jsonText("details", details.substr(0, 4000));
    if (proposalId > 0) {
        body += ",\"proposal_id\":" + std::to_string(proposalId);
    }
    body += "}";
    return callApi(
        L"POST", L"/api/real-trading/events", body, 201, response, error);
}