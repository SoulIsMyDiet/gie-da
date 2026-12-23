#include "ComparisonCodec.h"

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

/**
 * Buduje poprawną linię podsumowania (17 pól).
 */
std::string summaryLine() {
    std::string line;
    for (int index = 0; index < 17; ++index) {
        line += (index == 0 ? "" : "\t") + std::to_string(index);
    }
    return line;
}

/**
 * Buduje wiersz z 33 kolumnami; wskazana kolumna dostaje własną treść.
 */
std::string rowLine(std::size_t column, const std::string& value) {
    std::string line;
    for (std::size_t index = 0; index < 33; ++index) {
        line += index == 0 ? "" : "\t";
        line += index == column ? value : "";
    }
    return line;
}

} // namespace

int main() {
    ComparisonTable table;
    std::string error;
    const std::string text =
        summaryLine() + "\n" + rowLine(3, "Alg%20X") + "\n" +
        rowLine(11, "0.0002") + "\n";
    check(ComparisonCodec::parse(text, table, error), "poprawna odpowiedź");
    check(table.rows.size() == 2, "dwa wiersze");
    check(table.summary.fields[16] == "16", "podsumowanie");
    check(table.rows[0].cells[3] == "Alg X", "tekst dekodowany");
    check(table.rows[0].cells[11].empty(), "brak danych zostaje pusty");
    check(table.rows[1].cells[11] == "0.0002", "liczba bez zmian");

    check(!ComparisonCodec::parse("a\tb\n", table, error),
          "zła liczba pól podsumowania");
    check(!ComparisonCodec::parse(summaryLine() + "\nx\ty\n", table, error),
          "zła liczba kolumn wiersza");
    check(!ComparisonCodec::parse("", table, error), "brak podsumowania");
    check(!ComparisonCodec::parse(
              summaryLine() + "\n" + rowLine(3, "%ZZ"), table, error),
          "błędne kodowanie procentowe");

    ComparisonFilters filters;
    check(ComparisonCodec::buildQuery(filters) ==
              "/api/real-trading/comparison/table",
          "bez filtrów brak zapytania");
    filters.algorithm = "A B&c";
    filters.status = "zamknięta";
    const std::string query = ComparisonCodec::buildQuery(filters);
    check(query.find("algorithm=A%20B%26c") != std::string::npos,
          "algorytm zakodowany");
    check(query.find("status=zamkni%C4%99ta") != std::string::npos,
          "polskie znaki zakodowane w UTF-8");
    return failures == 0 ? 0 : 1;
}
