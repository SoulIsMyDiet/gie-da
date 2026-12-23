#include "RealTradeCriteriaBuilder.h"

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

std::string describe(const RealTradeCriteriaGroup& group) {
    return RealTradeCriteriaBuilder::describeGroup(
        group,
        [](const std::string& column) {
            return column == "product" ? "Instrument" : column;
        },
        [](const std::string&, const std::string& value) { return value; });
}

} // namespace

int main() {
    RealTradeCriteriaBuilder builder;
    check(builder.empty(), "nowy kreator jest pusty");
    check(!builder.setGroup("product", {}), "pusta lista wartości odrzucona");
    check(!builder.setGroup("product", {""}), "pusta wartość odrzucona");
    check(!builder.setGroup("", {"A"}), "pusta kolumna odrzucona");
    check(builder.empty(), "odrzucone grupy nic nie zmieniają");

    check(builder.setGroup("product", {"EUR/USD"}), "jeden instrument");
    check(builder.toCriteria().at("product").size() == 1, "jedna wartość");

    check(builder.setGroup("product", {"EUR/USD", "USD/JPY", "EUR/USD"}),
          "dwa instrumenty");
    check(builder.groups().size() == 1, "ta sama kolumna to jedna grupa");
    check(builder.groups()[0].values.size() == 2, "duplikaty usunięte");
    check(describe(builder.groups()[0]) == "Instrument = EUR/USD LUB USD/JPY",
          "opis grupy łączy wartości przez LUB: " + describe(builder.groups()[0]));

    builder.setGroup("direction", {"long"});
    builder.setGroup("algorithm_name", {"ChatGPT"});
    check(builder.groups().size() == 3, "trzy grupy kryteriów");
    check(builder.groups()[1].column == "direction",
          "kolejność dodawania zachowana");
    check(builder.toCriteria().size() == 3,
          "każda grupa to osobna kolumna (łączone przez I)");

    builder.setGroup("direction", {"long", "short"});
    check(builder.findGroup("direction")->values.size() == 2,
          "edycja zastępuje wartości grupy");
    check(builder.groups().size() == 3, "edycja nie dodaje nowej grupy");

    check(builder.removeGroup("direction"), "usunięcie grupy");
    check(!builder.removeGroup("direction"), "powtórne usunięcie niemożliwe");
    check(builder.findGroup("direction") == nullptr, "grupa zniknęła");
    check(builder.groups().size() == 2, "zostały dwie grupy");

    RealTradeCriteriaBuilder legacy;
    legacy.load({{"signal_status", {"long"}}, {"product", {}},
                 {"ai_decision", {"accept", "decline"}}});
    check(legacy.groups().size() == 2, "stary filtr: puste grupy pominięte");
    check(legacy.toCriteria().at("ai_decision").size() == 2,
          "stary filtr zachowuje wartości");
    legacy.load({});
    check(legacy.empty(), "load zastępuje zawartość");

    if (failures == 0) {
        std::cout << "Wszystkie testy kreatora kryteriów przeszły.\n";
    }
    return failures == 0 ? EXIT_SUCCESS : EXIT_FAILURE;
}
