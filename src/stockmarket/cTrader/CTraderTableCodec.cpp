#include "CTraderTableCodec.h"

#include "TsvText.h"

namespace CTraderTableCodec {

// Backend
bool parseStatus(std::string_view table, CTraderStatus& status) {
    status = CTraderStatus{};
    bool hasEnvironment = false;
    bool hasAuthorized = false;
    for (const auto line : TsvText::splitKeepingEmpty(table, '\n')) {
        const auto cells = TsvText::splitKeepingEmpty(line, '\t');
        if (cells.size() != 2) {
            continue;
        }
        const std::string value(cells[1]);
        if (cells[0] == "environment") {
            status.environment = value;
            hasEnvironment = true;
        } else if (cells[0] == "authorized") {
            status.authorized = value == "1";
            hasAuthorized = true;
        } else if (cells[0] == "account") {
            status.accountLogin = value;
        } else if (cells[0] == "message") {
            status.message = value;
        }
    }
    return hasEnvironment && hasAuthorized;
}

bool parseAccounts(
    std::string_view table, std::vector<CTraderAccount>& accounts) {
    accounts.clear();
    for (const auto line : TsvText::splitKeepingEmpty(table, '\n')) {
        if (line.empty()) {
            continue;
        }
        const auto cells = TsvText::splitKeepingEmpty(line, '\t');
        // Identyfikator trafia do adresu URL, więc musi składać się z cyfr.
        if (cells.size() != 4 || cells[0].empty() ||
            cells[0].find_first_not_of("0123456789") !=
                std::string_view::npos) {
            accounts.clear();
            return false;
        }
        accounts.push_back(CTraderAccount{
            std::string(cells[0]), std::string(cells[1]),
            std::string(cells[2]), cells[3] == "1"});
    }
    return true;
}

} // namespace CTraderTableCodec
