#include "AmountParser.h"
#include "RealTradeProposalCodec.h"
#include "RealTradeProposalQueue.h"
#include "TradePriceCalculator.h"

#include <cmath>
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
 * Porównuje liczby z tolerancją błędu zaokrągleń.
 */
bool near(double left, double right) {
    return std::fabs(left - right) < 1e-9;
}

/**
 * Buduje kwotowanie na żywo ze świeżym znacznikiem czasu.
 */
LiveQuote makeQuote(double bid, double ask, double tick) {
    LiveQuote quote;
    quote.bidAvailable = quote.askAvailable = true;
    quote.bid = bid;
    quote.ask = ask;
    quote.minTick = tick;
    quote.receivedAtUtcMs = 1'000'000;
    return quote;
}

/**
 * Buduje propozycję z odległościami TP i SL.
 */
RealTradeProposal makeProposal(
    TradeDirection direction, double takeProfit, double stopLoss) {
    RealTradeProposal proposal;
    proposal.direction = direction;
    proposal.takeProfitDistance = takeProfit;
    proposal.stopLossDistance = stopLoss;
    return proposal;
}

/**
 * Sprawdza przykład z zadania: LONG, wejście 100 -> 101, TP +2, SL -1.
 */
void testLongKeepsDistances() {
    MarketLevels levels;
    std::string error;
    const bool ok = TradePriceCalculator::computeLevels(
        makeProposal(TradeDirection::Long, 2.0, 1.0),
        makeQuote(100.5, 101.0, 0.25), levels, error);
    check(ok, "LONG powinien się policzyć");
    check(near(levels.entryPrice, 101.0), "LONG wchodzi po ask");
    check(near(levels.takeProfit, 103.0), "LONG TP = 103");
    check(near(levels.stopLoss, 100.0), "LONG SL = 100");
}

/**
 * SHORT wchodzi po bid, a TP leży poniżej, SL powyżej wejścia.
 */
void testShortKeepsDistances() {
    MarketLevels levels;
    std::string error;
    const bool ok = TradePriceCalculator::computeLevels(
        makeProposal(TradeDirection::Short, 2.0, 1.0),
        makeQuote(100.0, 100.5, 0.25), levels, error);
    check(ok, "SHORT powinien się policzyć");
    check(near(levels.entryPrice, 100.0), "SHORT wchodzi po bid");
    check(near(levels.takeProfit, 98.0), "SHORT TP = 98");
    check(near(levels.stopLoss, 101.0), "SHORT SL = 101");
}

/**
 * Ceny są zaokrąglane do kroku ceny kontraktu.
 */
void testTickRounding() {
    check(near(TradePriceCalculator::roundToTick(100.12, 0.25), 100.0),
          "zaokrąglenie w dół do 0.25");
    check(near(TradePriceCalculator::roundToTick(100.13, 0.25), 100.25),
          "zaokrąglenie w górę do 0.25");
    check(near(TradePriceCalculator::roundToTick(1.08523, 0.00005), 1.08525),
          "krok forexowy");
}

/**
 * Odległość mniejsza niż połowa kroku znika po zaokrągleniu – poziomy
 * są wtedy odrzucane zamiast wysyłać błędne zlecenie.
 */
void testInvalidLevelsAreRejected() {
    MarketLevels levels;
    std::string error;
    check(!TradePriceCalculator::computeLevels(
              makeProposal(TradeDirection::Long, 2.0, 0.05),
              makeQuote(100.0, 100.0, 0.25), levels, error),
          "SL zlany z wejściem po zaokrągleniu");
    check(!error.empty(), "powód odrzucenia");
    check(!TradePriceCalculator::computeLevels(
              makeProposal(TradeDirection::Long, 2.0, 1.0),
              makeQuote(100.0, 100.0, 0.0), levels, error),
          "nieznany krok ceny");
    check(!TradePriceCalculator::computeLevels(
              makeProposal(TradeDirection::Long, 2.0, 200.0),
              makeQuote(100.0, 100.0, 0.25), levels, error),
          "SL poniżej zera");
}

/**
 * Ocena świeżości: brak danych, opóźnione, stare, poprawne.
 */
void testQuoteEvaluation() {
    const std::int64_t now = 1'005'000;
    check(TradePriceCalculator::evaluateQuote(LiveQuote{}, now, 15000) ==
              QuoteStatus::Unavailable,
          "pusty LiveQuote to brak danych");
    LiveQuote delayed = makeQuote(1, 2, 0.1);
    delayed.delayed = true;
    check(TradePriceCalculator::evaluateQuote(delayed, now, 15000) ==
              QuoteStatus::Delayed,
          "dane opóźnione blokują");
    check(TradePriceCalculator::evaluateQuote(
              makeQuote(1, 2, 0.1), 1'020'001, 15000) == QuoteStatus::Stale,
          "stare dane");
    check(TradePriceCalculator::evaluateQuote(
              makeQuote(1, 2, 0.1), 999'000, 15000) == QuoteStatus::Stale,
          "czas z przyszłości");
    check(TradePriceCalculator::evaluateQuote(
              makeQuote(2, 1, 0.1), now, 15000) == QuoteStatus::Invalid,
          "bid wyższy niż ask");
    check(TradePriceCalculator::evaluateQuote(
              makeQuote(1, 2, 0.0), now, 15000) == QuoteStatus::UnknownTick,
          "brak kroku ceny");
    check(TradePriceCalculator::evaluateQuote(
              makeQuote(1, 2, 0.1), now, 15000) == QuoteStatus::Ok,
          "świeże dane są poprawne");
}

/**
 * Kodek: poprawny wiersz, brak AI jako pusty tekst, uszkodzone wiersze.
 */
void testProposalCodec() {
    std::vector<RealTradeProposal> proposals;
    std::string error;
    const std::string row =
        "7\t11\t12\t3\tlong\t100.5\t102.5\t99.5\t2.0\t1.0\t10.00\t"
        "2026-12-22T00:17:44.123456\t2026-12-22T00:12:00\tGER30\tAlgo%20A\t\t\t";
    check(RealTradeProposalCodec::parseProposalTable(row, proposals, error),
          "poprawny wiersz");
    check(proposals.size() == 1 && proposals[0].id == 7, "id");
    check(proposals[0].algorithmName == "Algo A", "dekodowanie tekstu");
    check(proposals[0].aiName.empty(), "brak AI to pusty tekst");
    check(near(proposals[0].takeProfitDistance, 2.0), "odległość TP");
    check(proposals[0].amountPln == "10.00", "kwota");
    check(!RealTradeProposalCodec::parseProposalTable(
              "1\t2", proposals, error) && proposals.empty(),
          "zła liczba kolumn");
    // Uszkodzony wiersz nie blokuje poprawnego.
    check(!RealTradeProposalCodec::parseProposalTable(
              "x\n" + row, proposals, error) && proposals.size() == 1,
          "poprawny wiersz po błędnym");
    std::int64_t ms = 0;
    check(RealTradeProposalCodec::parseUtcTimestamp(
              "1970-01-02T00:00:01.5", ms) && ms == 86'401'500,
          "znacznik czasu");
    check(!RealTradeProposalCodec::parseUtcTimestamp("2026-13-01T00:00:00", ms),
          "zły miesiąc");
}

/**
 * Kolejka: duplikat odrzucony, druga propozycja czeka, brak utraty.
 */
void testQueue() {
    RealTradeProposalQueue queue;
    RealTradeProposal first;
    first.id = 1;
    RealTradeProposal second;
    second.id = 2;
    check(queue.push(first), "pierwsza propozycja");
    check(queue.push(second), "druga propozycja");
    check(!queue.push(first), "duplikat odrzucony");
    check(queue.current()->id == 1, "bieżąca się nie zmienia");
    check(queue.waitingCount() == 1, "druga czeka");
    check(queue.finishCurrent() && queue.current()->id == 2, "kolejna");
    check(!queue.finishCurrent() && !queue.hasCurrent(), "pusta kolejka");
    check(!queue.push(second), "obsłużona nie wraca");
}

/**
 * Kwota: przecinek i kropka, limity i złe formaty.
 */
void testAmountParser() {
    std::string amount;
    check(AmountParser::normalizePln("10", amount) && amount == "10", "10");
    check(AmountParser::normalizePln("2,5", amount) && amount == "2.5",
          "przecinek");
    check(!AmountParser::normalizePln("0", amount), "zero odrzucone");
    check(!AmountParser::normalizePln("1.234", amount), "3 miejsca");
    check(!AmountParser::normalizePln("-5", amount), "ujemna");
    check(!AmountParser::normalizePln("abc", amount), "tekst");
    check(!AmountParser::normalizePln("", amount), "pusta");
    check(!AmountParser::normalizePln("1000001", amount), "powyżej limitu");
}

} // namespace

int main() {
    testAmountParser();
    testLongKeepsDistances();
    testShortKeepsDistances();
    testTickRounding();
    testInvalidLevelsAreRejected();
    testQuoteEvaluation();
    testProposalCodec();
    testQueue();
    if (failures == 0) {
        std::cout << "Wszystkie testy propozycji przeszły.\n";
    }
    return failures == 0 ? 0 : 1;
}
