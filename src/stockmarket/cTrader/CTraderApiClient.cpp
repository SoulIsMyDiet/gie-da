#include "CTraderApiClient.h"

#include "CTraderTableCodec.h"
#include "LocalApiRequest.h"
#include "RealTradeFilterCodec.h"

namespace {

// Serwer łączy się z cTrader (kilka żądań po maks. 15 s), więc czekamy dłużej.
constexpr unsigned long brokerTimeoutMs = 60000;

/**
 * Wykonuje żądanie i zamienia kod inny niż 200 na komunikat dla użytkownika.
 * @return true dla odpowiedzi 200.
 */
bool callApi(
    const wchar_t* method, const std::wstring& path, std::string& response,
    std::string& error) {
    unsigned long status = 0;
    if (!LocalApi::sendRequest(
            method, path, "", status, response, error, brokerTimeoutMs)) {
        return false;
    }
    if (status == 200) {
        return true;
    }
    const std::string detail =
        RealTradeFilterCodec::extractErrorDetail(response);
    error = detail.empty()
        ? "Lokalne API zwróciło HTTP " + std::to_string(status) + "."
        : detail;
    return false;
}

} // namespace

// Backend
bool CTraderApiClient::fetchStatus(CTraderStatus& status, std::string& error) {
    std::string response;
    if (!callApi(L"GET", L"/api/ctrader/status", response, error)) {
        return false;
    }
    if (!CTraderTableCodec::parseStatus(response, status)) {
        error = "Nieczytelna odpowiedź o stanie cTrader.";
        return false;
    }
    return true;
}

bool CTraderApiClient::startAuthorization(
    std::string& url, std::string& error) {
    return callApi(L"POST", L"/api/ctrader/authorization", url, error);
}

bool CTraderApiClient::fetchAccounts(
    std::vector<CTraderAccount>& accounts, std::string& error) {
    std::string response;
    if (!callApi(L"GET", L"/api/ctrader/accounts", response, error)) {
        return false;
    }
    if (!CTraderTableCodec::parseAccounts(response, accounts)) {
        error = "Nieczytelna lista rachunków cTrader.";
        return false;
    }
    return true;
}

bool CTraderApiClient::selectAccount(
    const std::string& accountId, std::string& error) {
    std::string response;
    // Identyfikator został sprawdzony przez parser (same cyfry ASCII).
    return callApi(
        L"PUT",
        L"/api/ctrader/account?account_id=" +
            std::wstring(accountId.begin(), accountId.end()),
        response, error);
}
