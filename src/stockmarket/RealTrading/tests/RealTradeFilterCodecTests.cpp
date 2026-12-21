#include "RealTradeFilterCodec.h"

#include <cstdlib>
#include <iostream>
#include <string>

namespace {

int failures = 0;

/**
 * Zgłasza niepowodzenie testu, gdy warunek nie jest spełniony.
 */
void check(bool condition, const std::string& description) {
    if (!condition) {
        std::cerr << "BŁĄD: " << description << '\n';
        ++failures;
    }
}

} // namespace

int main() {
    std::vector<RealTradeFilter> filters;
    std::string error;
    const std::string table =
        "3\t1\t300\t10.00\tMoj%20filtr\tproduct=GER30|ES;ai_decision=buy\n"
        "4\t0\t60\t5\tB\tproduct=a%7Cb\n";
    check(RealTradeFilterCodec::parseFilterTable(table, filters, error),
          "poprawna tabela powinna się wczytać");
    check(filters.size() == 2, "dwa filtry");
    check(filters[0].id == 3 && filters[0].active, "id i aktywność");
    check(filters[0].name == "Moj filtr", "nazwa dekodowana");
    check(filters[0].criteria["product"].size() == 2, "dwie wartości");
    check(filters[1].criteria["product"][0] == "a|b", "separator w wartości");
    check(!RealTradeFilterCodec::parseFilterTable("x\ty", filters, error),
          "zła liczba kolumn");
    check(!RealTradeFilterCodec::parseFilterTable(
              "0\t1\t300\t10\tn\t", filters, error),
          "id równe 0 jest błędne");
    check(RealTradeFilterCodec::parseFilterTable("", filters, error) &&
              filters.empty(),
          "pusta odpowiedź to brak filtrów");

    RealTradeFilter filter;
    filter.name = "A\"B";
    filter.criteria["product"] = {"GER30"};
    const std::string json = RealTradeFilterCodec::buildFilterJson(filter);
    check(json ==
              "{\"name\":\"A\\\"B\",\"filters\":{\"product\":[\"GER30\"]},"
              "\"max_signal_age_seconds\":300,"
              "\"default_amount_pln\":\"10\"}",
          "JSON filtra: " + json);

    check(RealTradeFilterCodec::extractErrorDetail(
              "{\"detail\":\"Filtr o takiej nazwie ju\\u017c istnieje.\"}") ==
              "Filtr o takiej nazwie już istnieje.",
          "polskie znaki w błędzie");
    check(RealTradeFilterCodec::extractErrorDetail(
              "{\"detail\":[{\"msg\":\"x\"}]}").empty(),
          "tablica błędów walidacji jest pomijana");

    if (failures == 0) {
        std::cout << "Wszystkie testy kodeka filtrów przeszły.\n";
    }
    return failures == 0 ? EXIT_SUCCESS : EXIT_FAILURE;
}
