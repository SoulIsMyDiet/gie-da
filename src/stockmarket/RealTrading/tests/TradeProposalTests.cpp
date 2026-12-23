#include "AmountParser.h"
#include "OrderSizing.h"
#include "RealTradeApprovalService.h"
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

/**
 * Atrapa bramy IBKR do testów serwisu zatwierdzania (Backend).
 */
class FakeGateway : public OrderGateway {
public:
    bool connected = true;
    TradingEnvironment env = TradingEnvironment::Paper;
    double fxRate = 4.0;
    ContractSpec spec;
    bool submitFails = false;
    int submitCalls = 0;
    BracketOrderRequest lastRequest;

    FakeGateway() {
        spec.known = true;
        spec.currency = "USD";
        spec.minTick = 0.00005;
        spec.minimumSize = 1.0;
        spec.sizeIncrement = 1.0;
    }
    bool isConnected() const override { return connected; }
    TradingEnvironment environment() const override { return env; }
    std::string accountId() const override { return "DU123"; }
    ContractSpec contractSpec(const std::string&) const override {
        return spec;
    }
    double plnPerUnit(const std::string&) const override { return fxRate; }
    bool reserveOrderIds(OrderIds& ids, std::string&) override {
        ids.entry = 10;
        ids.takeProfit = 11;
        ids.stopLoss = 12;
        return true;
    }
    bool submitBracket(
        const BracketOrderRequest& request, std::string& error) override {
        ++submitCalls;
        lastRequest = request;
        if (submitFails) {
            error = "rozłączono";
            return false;
        }
        return true;
    }
};

/**
 * Atrapa magazynu zleceń; zapamiętuje kolejność wywołań (Backend).
 */
class FakeStore : public OrderStore {
public:
    bool claimOk = true;
    bool createOk = true;
    std::string calls;
    std::string lastStatus;
    bool finishedOrdered = false;
    NewOrderRecord lastRecord;

    bool claim(std::uint64_t, const std::string&, std::string& e) override {
        calls += "C";
        if (!claimOk) {
            e = "już zatwierdzana";
        }
        return claimOk;
    }
    bool createOrder(const NewOrderRecord& record, std::string& e) override {
        calls += "O";
        lastRecord = record;
        if (!createOk) {
            e = "błąd zapisu";
        }
        return createOk;
    }
    bool setOrderStatus(
        const std::string&, const std::string& s, const std::string&,
        std::string&) override {
        lastStatus = s;
        return true;
    }
    bool finish(
        std::uint64_t, bool ordered, const std::string&,
        std::string&) override {
        calls += "F";
        finishedOrdered = ordered;
        return true;
    }
};

/** Buduje poprawne żądanie zatwierdzenia LONG dla EUR/USD z ask 1.1000. */
ApprovalRequest makeRequest() {
    ApprovalRequest request;
    request.proposal.id = 7;
    request.proposal.product = "EURUSD";
    request.proposal.direction = TradeDirection::Long;
    request.proposal.simulatedEntryPrice = 1.0990;
    request.proposal.takeProfitDistance = 0.0020;
    request.proposal.stopLossDistance = 0.0010;
    request.amountPln = "10000";
    request.quote.bidAvailable = request.quote.askAvailable = true;
    request.quote.bid = 1.0998;
    request.quote.ask = 1.1000;
    request.quote.minTick = 0.00005;
    request.quote.receivedAtUtcMs = 1000000;
    request.levels.entryPrice = 1.1000;
    return request;
}

LiveQuote freshQuote() { return makeRequest().quote; }

/**
 * Sprawdza sizing: zaokrąglenie w dół i brak automatycznego podnoszenia kwoty.
 */
void testSizing() {
    SizingInput input;
    input.amountPln = 10000;
    input.plnPerCurrencyUnit = 4.0;
    input.price = 1.1;
    input.minimumSize = 1.0;
    input.sizeIncrement = 1.0;
    SizingResult result = OrderSizing::computeQuantity(input);
    check(result.ok && near(result.quantity, 2272.0), "ilość zaokrąglona w dół");
    input.amountPln = 3;
    result = OrderSizing::computeQuantity(input);
    check(!result.ok && !result.message.empty(),
          "za mała kwota: odmowa z komunikatem");
    input.amountPln = 0;
    check(!OrderSizing::computeQuantity(input).ok, "zerowa kwota");

    // Instrument bez ułamków (np. EUR/USD): krok 0,01 z IBKR nie wystarcza.
    SizingInput fx;
    fx.amountPln = 5.0;
    fx.plnPerCurrencyUnit = 4.15383;
    fx.price = 1.1204;
    fx.minimumSize = 0.01;
    fx.sizeIncrement = 0.01;
    SizingResult fxResult = OrderSizing::computeQuantity(fx);
    check(fxResult.ok && near(fxResult.quantity, 1.0) &&
              fxResult.notionalPln <= 5.0,
          "bez ułamków: największa całkowita ilość w budżecie (1, nie 1,07)");
    fx.amountPln = 4.0;
    fxResult = OrderSizing::computeQuantity(fx);
    check(!fxResult.ok && !fxResult.message.empty(),
          "bez ułamków: budżet poniżej 1 jednostki blokuje zlecenie");
    fx.amountPln = 10.0;
    fxResult = OrderSizing::computeQuantity(fx);
    check(fxResult.ok && near(fxResult.quantity, 2.0),
          "bez ułamków: 10 PLN to 2 jednostki, bez zaokrąglania w górę");

    // Instrument z ułamkami: poprawny krok, bez zaokrąglania do całości.
    fx.fractionalAllowed = true;
    fx.amountPln = 5.0;
    fxResult = OrderSizing::computeQuantity(fx);
    check(fxResult.ok && near(fxResult.quantity, 1.07),
          "ułamki dozwolone: krok 0,01");

    // Minimum brokera większe niż krok całkowity.
    SizingInput lot;
    lot.amountPln = 100.0;
    lot.plnPerCurrencyUnit = 1.0;
    lot.price = 10.0;
    lot.minimumSize = 20.0;
    lot.sizeIncrement = 5.0;
    check(!OrderSizing::computeQuantity(lot).ok,
          "ilość poniżej minimum brokera: blokada");
    lot.amountPln = 230.0;
    const SizingResult lotResult = OrderSizing::computeQuantity(lot);
    check(lotResult.ok && near(lotResult.quantity, 20.0),
          "krok 5: 23 → 20 (w dół do wielokrotności kroku)");
}

/** Sprawdza limit wejścia z buforem poślizgu dla LONG i SHORT. */
void testEntryLimit() {
    const LiveQuote quote = freshQuote();
    const double longLimit =
        OrderSizing::computeEntryLimit(TradeDirection::Long, quote, 0.001);
    check(longLimit > quote.ask, "LONG: limit powyżej ask");
    const double shortLimit =
        OrderSizing::computeEntryLimit(TradeDirection::Short, quote, 0.001);
    check(shortLimit < quote.bid && shortLimit > 0, "SHORT: limit poniżej bid");
}

/** Przepływ serwisu: sukces oraz wszystkie odmowy bez wysyłki. */
void testApprovalService() {
    const std::int64_t now = 1005000;
    auto makeService = [&](FakeGateway& g, FakeStore& s, LiveQuote q) {
        return RealTradeApprovalService(
            g, s, [q](const std::string&) { return q; },
            [now] { return now; });
    };
    {
        FakeGateway gateway;
        FakeStore store;
        auto service = makeService(gateway, store, freshQuote());
        const ApprovalResult result = service.approve(makeRequest());
        check(result.accepted, "poprawne zatwierdzenie");
        check(store.calls == "COF" && store.finishedOrdered,
              "zapis zlecenia PRZED wysyłką, potem finish(ordered)");
        check(gateway.submitCalls == 1, "jedna wysyłka");
        check(gateway.lastRequest.takeProfit > 1.1000 &&
                  gateway.lastRequest.stopLoss < 1.1000,
              "LONG: TP nad, SL pod ceną wejścia");
    }
    {
        FakeGateway gateway;
        FakeStore store;
        gateway.connected = false;
        auto service = makeService(gateway, store, freshQuote());
        check(!service.approve(makeRequest()).accepted && gateway.submitCalls == 0,
              "brak połączenia: odmowa");
    }
    {
        FakeGateway gateway;
        FakeStore store;
        gateway.env = TradingEnvironment::Live;
        auto service = makeService(gateway, store, freshQuote());
        check(service.approve(makeRequest()).accepted &&
                  gateway.submitCalls == 1 &&
                  gateway.lastRequest.accountId == "DU123",
              "LIVE: zlecenie przekazane jak na PAPER");
        gateway.env = TradingEnvironment::Unknown;
        const int callsBefore = gateway.submitCalls;
        check(!service.approve(makeRequest()).accepted &&
                  gateway.submitCalls == callsBefore,
              "nieznane środowisko: odmowa");
    }
    {
        FakeGateway gateway;
        FakeStore store;
        LiveQuote stale = freshQuote();
        stale.receivedAtUtcMs = now - 60000;
        auto service = makeService(gateway, store, stale);
        check(!service.approve(makeRequest()).accepted && gateway.submitCalls == 0,
              "nieaktualna cena: odmowa");
        LiveQuote delayed = freshQuote();
        delayed.delayed = true;
        auto delayedService = makeService(gateway, store, delayed);
        check(!delayedService.approve(makeRequest()).accepted,
              "dane opóźnione: odmowa");
    }
    {
        FakeGateway gateway;
        FakeStore store;
        LiveQuote moved = freshQuote();
        moved.ask = 1.2500;
        moved.bid = 1.2498;
        auto service = makeService(gateway, store, moved);
        check(!service.approve(makeRequest()).accepted && gateway.submitCalls == 0,
              "zmiana ceny powyżej 10% względem okna: odmowa");
    }
    {
        FakeGateway gateway;
        FakeStore store;
        LiveQuote moved = freshQuote();
        moved.ask = 1.1550;
        moved.bid = 1.1548;
        auto service = makeService(gateway, store, moved);
        check(service.approve(makeRequest()).accepted &&
                  gateway.submitCalls == 1,
              "zmiana ceny o 5% (poniżej bufora 10%): zlecenie przechodzi");
        check(std::fabs(gateway.lastRequest.entryLimit - 1.1550 * 1.05) < 0.0001,
              "limit wejścia = ask + 5%, a nie 10% dryfu");
        check(std::fabs(store.lastRecord.plannedEntryPrice - 1.1550) < 0.0001 &&
                  store.lastRecord.contractMultiplier > 0.0,
              "zapisano planowaną cenę wejścia i mnożnik kontraktu");
    }
    {
        FakeGateway gateway;
        FakeStore store;
        auto service = makeService(gateway, store, freshQuote());
        ApprovalRequest request = makeRequest();
        request.amountPln = "1";
        check(!service.approve(request).accepted && gateway.submitCalls == 0,
              "za mała kwota: odmowa");
        request = makeRequest();
        request.proposal.stopLossDistance = -0.001;
        check(!service.approve(request).accepted && gateway.submitCalls == 0,
              "nieprawidłowy SL: odmowa");
    }
    {
        FakeGateway gateway;
        FakeStore store;
        gateway.fxRate = 0.0;
        auto service = makeService(gateway, store, freshQuote());
        check(!service.approve(makeRequest()).accepted && gateway.submitCalls == 0,
              "brak kursu PLN: odmowa");
    }
    {
        FakeGateway gateway;
        FakeStore store;
        store.claimOk = false;
        auto service = makeService(gateway, store, freshQuote());
        check(!service.approve(makeRequest()).accepted && gateway.submitCalls == 0,
              "duplikat: brak wysyłki");
    }
    {
        FakeGateway gateway;
        FakeStore store;
        store.createOk = false;
        auto service = makeService(gateway, store, freshQuote());
        check(!service.approve(makeRequest()).accepted && gateway.submitCalls == 0,
              "błąd zapisu zlecenia: brak wysyłki");
    }
    {
        FakeGateway gateway;
        FakeStore store;
        gateway.submitFails = true;
        auto service = makeService(gateway, store, freshQuote());
        check(!service.approve(makeRequest()).accepted &&
                  store.lastStatus == "comm_error" && !store.finishedOrdered,
              "błąd wysyłki: comm_error i brak ponowienia");
    }
}

} // namespace

int main() {
    testSizing();
    testEntryLimit();
    testApprovalService();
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
