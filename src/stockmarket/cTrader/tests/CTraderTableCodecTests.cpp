#include "../CTraderTableCodec.h"

#include <iostream>

namespace {

/**
 * Wypisuje komunikat, gdy warunek testu nie jest spełniony.
 * @return 1 dla błędu, 0 dla sukcesu.
 */
int check(bool condition, const char* description) {
    if (!condition) {
        std::cerr << "Niepowodzenie: " << description << '\n';
        return 1;
    }
    return 0;
}

} // namespace

/** Sprawdza odczyt odpowiedzi endpointów cTrader. */
int main() {
    int failures = 0;
    CTraderStatus status;
    failures += check(
        CTraderTableCodec::parseStatus(
            "environment\tdemo\nauthorized\t1\naccount\t111\nmessage\t\n",
            status) &&
            status.authorized && status.accountLogin == "111",
        "odczyt stanu");
    failures += check(
        !CTraderTableCodec::parseStatus("<html>", status),
        "błędna odpowiedź stanu");

    std::vector<CTraderAccount> accounts;
    failures += check(
        CTraderTableCodec::parseAccounts("10\t111\tIC Markets\t1\n", accounts) &&
            accounts.size() == 1 && accounts[0].selected,
        "odczyt rachunków");
    failures += check(
        !CTraderTableCodec::parseAccounts("1&x=2\t1\ta\t0\n", accounts) &&
            accounts.empty(),
        "niebezpieczny identyfikator");
    return failures == 0 ? 0 : 1;
}
