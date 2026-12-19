#include <cstdlib>
#include <iostream>
#include <string>

#include "NavigationHistory.h"
#include "TransactionChartLayout.h"
#include "TransactionDetailsFormatter.h"
#include "TransactionDetailsParser.h"

namespace {

int failures = 0;

/**
 * Sprawdza warunek i wypisuje komunikat przy niepowodzeniu.
 * @param condition Oczekiwany prawdziwy warunek.
 * @param description Opis sprawdzenia.
 */
void check(bool condition, const std::string& description) {
    if (!condition) {
        ++failures;
        std::cerr << "BŁĄD: " << description << "\n";
    }
}

/** Buduje linię KV w formacie odpowiedzi API. */
std::string kv(const std::string& key, const std::string& value) {
    return "KV\t" + key + "\t" + value + "\n";
}

/** Buduje linię AI z 22 polami. */
std::string aiLine(
    const std::string& provider, const std::string& decision,
    const std::string& used) {
    return "AI\t1\t7\t1\t" + provider + "\tmodel\tnazwa\t" + decision +
           "\t\ttryb\t\t2026-01-01 10:00:00\tv3\tpowod%20AI\t\tpelna\t100\t110\t90"
           "\tlong\tclosed\t" + used + "\n";
}

/** Test 2-3, 7, 9: parsowanie transakcji LONG, SHORT i pustych pól. */
void testParserBasics() {
    TransactionDetails details;
    std::string error;
    const std::string longResponse = kv("transaction_id", "7") +
        kv("signal_id", "42") + kv("direction", "long") + kv("saldo", "");
    check(TransactionDetailsParser::parseDetails(longResponse, details, error),
          "parser przyjmuje poprawną odpowiedź LONG");
    check(details.value("transaction_id") == "7", "ID transakcji odczytane");
    check(details.value("signal_id") == "42",
          "transakcja powiązana z właściwym sygnałem");
    check(details.value("direction") == "long", "kierunek LONG");
    check(!details.has("saldo"), "puste pole oznacza brak danych");
    check(!details.has("nieistniejace"), "brakujący klucz to brak danych");

    TransactionDetails shortDetails;
    check(TransactionDetailsParser::parseDetails(
              kv("direction", "short"), shortDetails, error),
          "parser przyjmuje SHORT");
    check(shortDetails.value("direction") == "short", "kierunek SHORT");
}

/** Test 10: wiele decyzji AI, w tym jedna wyróżniona jako użyta. */
void testParserMultipleDecisions() {
    TransactionDetails details;
    std::string error;
    const std::string response = kv("transaction_id", "7") +
        aiLine("openai", "accept", "1") + aiLine("xai", "decline", "0");
    check(TransactionDetailsParser::parseDetails(response, details, error),
          "parser przyjmuje wiele decyzji AI");
    check(details.aiDecisions.size() == 2, "obie decyzje AI są zachowane");
    check(details.aiDecisions[0].usedByThisTransaction,
          "pierwsza decyzja oznaczona jako użyta");
    check(!details.aiDecisions[1].usedByThisTransaction,
          "druga decyzja nie jest użyta");
    check(details.aiDecisions[0].reason == "powod AI",
          "argumentacja jest dekodowana");
    check(details.aiDecisions[1].providerId == "xai", "provider odczytany");
    check(details.aiDecisions[0].afterTransactionMessage.empty(),
          "puste pole pozostaje puste");
}

/** Test 9, 11: świece, błędne linie i dekodowanie procentowe. */
void testParserCandlesAndErrors() {
    TransactionDetails details;
    std::string error;
    const std::string response = kv("transaction_id", "7") +
        "CND\t1700000000\t1.0\t2.0\t0.5\t1.5\t\t\n" +
        "CND\t1700000060\t1.5\t2.5\t1.0\t2.0\t1.9\t2.1\n";
    check(TransactionDetailsParser::parseDetails(response, details, error),
          "parser przyjmuje świece");
    check(details.candles.size() == 2, "dwie świece");
    check(details.candles[0].bid.empty(), "brak Bid pozostaje pusty");
    check(details.candles[1].ask == "2.1", "Ask odczytany osobno od OHLC");

    check(!TransactionDetailsParser::parseDetails(
              "XYZ\tcos\n", details, error),
          "nieznany typ linii jest odrzucony");
    check(!error.empty(), "błąd ma opis");
    check(!TransactionDetailsParser::parseDetails("", details, error),
          "pusta odpowiedź jest odrzucona");

    std::string decoded;
    check(TransactionDetailsParser::decodePercent("A%41", decoded) &&
              decoded == "AA",
          "dekodowanie na końcu tekstu");
    check(!TransactionDetailsParser::decodePercent("A%4", decoded),
          "ucięty kod procentowy jest odrzucony");
    check(!TransactionDetailsParser::decodePercent("%ZZ", decoded),
          "niepoprawny kod szesnastkowy jest odrzucony");
}

/** Test 3: lista transakcji sygnału (link w szczegółach sygnału). */
void testSignalTransactions() {
    std::vector<SignalTransactionLink> links;
    std::string error;
    check(TransactionDetailsParser::parseSignalTransactions(
              "7\tv1\treal\tlong\tclosed\n9\tv2\tdemo\tshort\tawaiting\n",
              links, error),
          "lista transakcji sygnału poprawna");
    check(links.size() == 2 && links[1].transactionId == "9",
          "sygnał może mieć wiele transakcji");
    check(TransactionDetailsParser::parseSignalTransactions("", links, error) &&
              links.empty(),
          "sygnał bez transakcji daje pustą listę");
    check(!TransactionDetailsParser::parseSignalTransactions(
              "7\tv1\n", links, error),
          "linia z błędną liczbą pól jest odrzucona");
}

/** Test 4-6: historia nawigacji (sygnał <-> transakcja <-> lista). */
void testNavigationHistory() {
    NavigationHistory history;
    ViewLocation location;
    check(history.empty() && !history.pop(location),
          "pusta historia nie ma dokąd wrócić");

    history.push({ViewKind::TransactionsList, ""});
    history.push({ViewKind::TransactionDetails, "7"});
    check(history.size() == 2, "dwa wpisy w historii");
    check(history.pop(location) && location.kind == ViewKind::TransactionDetails &&
              location.id == "7",
          "Powrót ze szczegółów sygnału do szczegółów transakcji");
    check(history.pop(location) && location.kind == ViewKind::TransactionsList,
          "Powrót ze szczegółów transakcji do listy transakcji");
    check(history.empty(), "historia wyczerpana");

    history.push({ViewKind::SignalsList, ""});
    history.clear();
    check(history.empty(), "wejście z menu czyści historię");

    for (int index = 0; index < 500; ++index) {
        history.push({ViewKind::SignalDetails, std::to_string(index)});
    }
    check(history.size() <= 64, "historia ma ograniczoną głębokość");
    check(history.pop(location) && location.id == "499",
          "po przekroczeniu limitu zostają najnowsze wpisy");
}

/** Test 11: geometria wykresu (świece i poziomy TP/SL/wejście). */
void testChartLayout() {
    std::vector<TransactionCandle> candles;
    for (int index = 0; index < 10; ++index) {
        TransactionCandle candle;
        candle.openEpochUtc = 1700000000 + index * 60;
        candle.open = 100.0;
        candle.high = 101.0;
        candle.low = 99.0;
        candle.close = 100.5;
        candles.push_back(candle);
    }
    ChartLevels levels;
    levels.hasEntry = true;
    levels.entry = 100.0;
    levels.hasTakeProfit = true;
    levels.takeProfit = 110.0;
    levels.hasStopLoss = true;
    levels.stopLoss = 90.0;

    const TransactionChartLayout layout(candles, levels, 500, 200);
    check(layout.isDrawable(), "wykres da się narysować");
    check(layout.priceMax() >= 110.0 && layout.priceMin() <= 90.0,
          "skala obejmuje TP i SL");
    check(layout.yForPrice(110.0) < layout.yForPrice(90.0),
          "wyższa cena jest wyżej");
    check(layout.yForPrice(layout.priceMax()) >= 0 &&
              layout.yForPrice(layout.priceMin()) <= 200,
          "poziomy mieszczą się w obszarze wykresu");
    check(layout.xForEpoch(candles.back().openEpochUtc) >
              layout.xForEpoch(candles.front().openEpochUtc),
          "późniejsza świeca jest po prawej");

    const TransactionChartLayout empty({}, levels, 500, 200);
    check(!empty.isDrawable(), "brak świec: nie rysujemy sztucznych danych");

    std::vector<TransactionCandle> flat(1, candles.front());
    flat[0].open = flat[0].high = flat[0].low = flat[0].close = 5.0;
    const TransactionChartLayout flatLayout(flat, ChartLevels{}, 300, 100);
    check(flatLayout.isDrawable() && flatLayout.priceMax() > flatLayout.priceMin(),
          "płaskie dane mają niezerowy zakres cen");
}

/** Test 8, 9: etykiety, kolory wyniku i poziomy wykresu. */
void testFormatter() {
    namespace F = TransactionDetailsFormatter;
    check(F::displayValue("") == "brak", "brak danych to 'brak', nie 0");
    check(F::displayValue("0") == "0", "prawdziwe zero pozostaje zerem");
    check(F::directionLabel("long") == "LONG", "etykieta LONG");
    check(F::directionLabel("short") == "SHORT", "etykieta SHORT");
    check(F::statusLabel("closed") == "Zamknięta", "status zamknięta");
    check(F::statusLabel("in progress") == "W toku", "status w toku");
    check(F::statusLabel("awaiting") == "Oczekująca", "status oczekująca");
    check(F::exitReasonLabel("take_profit") == "Take Profit", "zakończenie TP");
    check(F::exitReasonLabel("stop_loss") == "Stop Loss", "zakończenie SL");
    check(F::exitReasonLabel("") == "nieustalona", "nieustalona przyczyna");
    check(F::toneOf("12.5") == ValueTone::Positive, "dodatni wynik");
    check(F::toneOf("-3") == ValueTone::Negative, "ujemny wynik");
    check(F::toneOf("0") == ValueTone::Neutral, "zero jest neutralne");
    check(F::toneOf("") == ValueTone::Missing, "brak to nie zero");
    check(F::toneOf("abc") == ValueTone::Missing, "tekst nie jest liczbą");

    TransactionDetails details;
    details.values["open_price"] = "100.5";
    details.values["take_profit"] = "110";
    const ChartLevels levels = F::buildChartLevels(details);
    check(levels.hasEntry && levels.entry == 100.5, "poziom wejścia");
    check(levels.hasTakeProfit && !levels.hasStopLoss,
          "brakujący SL nie jest wymyślany");

    const auto open = F::candleOpenFromEndEpoch("1700000060");
    check(open.has_value() && *open == 1700000000,
          "otwarcie świecy to koniec minus 60 s");
    check(!F::candleOpenFromEndEpoch("").has_value(), "brak czasu to brak");
}

}  // namespace

int main() {
    testParserBasics();
    testParserMultipleDecisions();
    testParserCandlesAndErrors();
    testSignalTransactions();
    testNavigationHistory();
    testChartLayout();
    testFormatter();
    if (failures == 0) {
        std::cout << "Wszystkie testy przeszły.\n";
        return EXIT_SUCCESS;
    }
    std::cerr << "Liczba błędów: " << failures << "\n";
    return EXIT_FAILURE;
}
