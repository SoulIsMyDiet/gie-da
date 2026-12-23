#include "RealTradeApprovalService.h"

#include "AmountParser.h"
#include "OrderSizing.h"
#include "TradePriceCalculator.h"

#include <charconv>
#include <cmath>

namespace {

/**
 * Zamienia kwotę z okna (np. "2.5") na liczbę.
 * @return false, jeśli tekst nie jest prawidłową kwotą PLN.
 */
bool parseAmount(const std::string& text, double& amount) {
    std::string normalized;
    if (!AmountParser::normalizePln(text, normalized)) {
        return false;
    }
    const auto result = std::from_chars(
        normalized.data(), normalized.data() + normalized.size(), amount);
    return result.ec == std::errc{};
}

} // namespace

RealTradeApprovalService::RealTradeApprovalService(
    OrderGateway& gateway, OrderStore& store, QuoteProvider quoteProvider,
    std::function<std::int64_t()> nowUtcMs)
    : gateway_(gateway),
      store_(store),
      quoteProvider_(std::move(quoteProvider)),
      nowUtcMs_(std::move(nowUtcMs)) {}

std::string RealTradeApprovalService::orderRefFor(std::uint64_t proposalId) {
    return "GD-" + std::to_string(proposalId);
}

ApprovalResult RealTradeApprovalService::refuse(
    const std::string& message) const {
    return {false, message + " Żadne zlecenie nie zostało wysłane."};
}

ApprovalResult RealTradeApprovalService::approve(
    const ApprovalRequest& request) {
    const RealTradeProposal& proposal = request.proposal;

    // 1. Środowisko i połączenie – bez nich nic nie wysyłamy.
    const TradingEnvironment environment = gateway_.environment();
    if (environment == TradingEnvironment::Unknown) {
        return refuse(
            "Nie rozpoznano konta IBKR (PAPER/LIVE). Sprawdź połączenie z "
            "IB Gateway.");
    }
    if (!gateway_.isConnected()) {
        return refuse("Brak połączenia z IB Gateway.");
    }

    // 2. Kontrakt IBKR (krok ceny, minimalna ilość, mnożnik, waluta).
    const ContractSpec spec = gateway_.contractSpec(proposal.product);
    if (!spec.known || spec.currency.empty()) {
        return refuse(
            "Brak szczegółów kontraktu " + proposal.product +
            " z IBKR (instrument może być niedostępny).");
    }

    // 3. Ponowny odczyt kwotowania – nie ufamy wartościom sprzed kliknięcia.
    const LiveQuote quote =
        quoteProvider_ ? quoteProvider_(proposal.product) : LiveQuote{};
    const QuoteStatus quoteStatus = TradePriceCalculator::evaluateQuote(
        quote, nowUtcMs_(), maximumQuoteAgeMs);
    if (quoteStatus != QuoteStatus::Ok) {
        return refuse(
            "Dane rynkowe: " + TradePriceCalculator::describeStatus(quoteStatus) +
            ".");
    }
    MarketLevels levels;
    std::string levelsError;
    if (!TradePriceCalculator::computeLevels(
            proposal, quote, levels, levelsError)) {
        return refuse("Nieprawidłowe poziomy TP/SL: " + levelsError);
    }
    // Cena nie może odjechać od tej, którą użytkownik widział w oknie.
    if (request.levels.entryPrice > 0.0 &&
        std::fabs(levels.entryPrice - request.levels.entryPrice) >
            request.levels.entryPrice * priceDriftTolerance) {
        return refuse(
            "Cena zmieniła się od ostatniego odświeżenia okna "
            "(było " + OrderSizing::formatNumber(request.levels.entryPrice, 6) +
            ", jest " + OrderSizing::formatNumber(levels.entryPrice, 6) +
            "). Sprawdź nowe poziomy i zatwierdź ponownie.");
    }

    // 4. Limit wejścia i spójność poziomów względem limitu.
    const double entryLimit =
        OrderSizing::computeEntryLimit(
            proposal.direction, quote, entryLimitBuffer);
    if (!(entryLimit > 0.0)) {
        return refuse("Nie można wyliczyć limitu ceny wejścia.");
    }
    const bool longTrade = proposal.direction == TradeDirection::Long;
    // Przy marginesie 5% limit może leżeć poza TP/SL, więc poziomy sprawdzamy
    // względem ceny wejścia (Ask/Bid); wykonanie poza poziomami pilnuje IBKR.
    const bool limitAllowsLevels = longTrade
        ? (levels.takeProfit > levels.entryPrice &&
           levels.stopLoss < levels.entryPrice)
        : (levels.takeProfit < levels.entryPrice &&
           levels.stopLoss > levels.entryPrice);
    if (!limitAllowsLevels) {
        return refuse(
            "TP lub SL leży po złej stronie ceny wejścia.");
    }

    // 5. Kwota PLN -> ilość (bez automatycznego zwiększania kwoty).
    double amountPln = 0.0;
    if (!parseAmount(request.amountPln, amountPln)) {
        return refuse("Nieprawidłowa kwota.");
    }
    const double fxRate = gateway_.plnPerUnit(spec.currency);
    if (!(fxRate > 0.0)) {
        return refuse(
            "Brak aktualnego kursu PLN do waluty " + spec.currency + ".");
    }
    SizingInput sizingInput;
    sizingInput.amountPln = amountPln;
    sizingInput.plnPerCurrencyUnit = fxRate;
    sizingInput.price = entryLimit;
    sizingInput.multiplier = spec.multiplier;
    sizingInput.minimumSize = spec.minimumSize;
    sizingInput.sizeIncrement = spec.sizeIncrement;
    sizingInput.fractionalAllowed = spec.fractionalAllowed;
    const SizingResult sizing = OrderSizing::computeQuantity(sizingInput);
    if (!sizing.ok) {
        return refuse(sizing.message);
    }

    // 6. Blokada propozycji w bazie: tylko jedno kliknięcie może przejść dalej.
    std::string error;
    if (!store_.claim(proposal.id, request.amountPln, error)) {
        return refuse("Nie można zablokować propozycji: " + error);
    }

    OrderIds ids;
    std::string finishError;
    if (!gateway_.reserveOrderIds(ids, error)) {
        store_.finish(proposal.id, false, error, finishError);
        return refuse("Nie udało się zarezerwować numerów zleceń: " + error);
    }

    BracketOrderRequest bracket;
    bracket.product = proposal.product;
    bracket.direction = proposal.direction;
    bracket.quantity = sizing.quantity;
    bracket.entryLimit = entryLimit;
    bracket.takeProfit = levels.takeProfit;
    bracket.stopLoss = levels.stopLoss;
    bracket.orderRef = orderRefFor(proposal.id);
    bracket.accountId = gateway_.accountId();
    bracket.ids = ids;

    NewOrderRecord record;
    record.proposalId = proposal.id;
    record.environment =
        environment == TradingEnvironment::Paper ? "paper" : "live";
    record.accountId = bracket.accountId;
    record.orderRef = bracket.orderRef;
    record.ids = ids;
    record.amountPln = request.amountPln;
    record.fxRateToPln = fxRate;
    record.currency = spec.currency;
    record.quantity = sizing.quantity;
    record.plannedEntryPrice = levels.entryPrice;
    record.contractMultiplier = spec.multiplier;
    record.entryLimit = entryLimit;
    record.takeProfit = levels.takeProfit;
    record.stopLoss = levels.stopLoss;
    record.quoteBid = quote.bid;
    record.quoteAsk = quote.ask;
    record.quoteReceivedAtUtcMs = quote.receivedAtUtcMs;

    // 7. Zlecenie trafia do bazy PRZED wysyłką: po awarii wiadomo, że
    // mogło zostać wysłane, więc zostanie sprawdzone u brokera, a nie powtórzone.
    if (!store_.createOrder(record, error)) {
        store_.finish(proposal.id, false, error, finishError);
        return refuse("Nie udało się zapisać zlecenia: " + error);
    }

    // 8. Przekazanie do wysyłki. false = nic nie wyszło do IBKR.
    if (!gateway_.submitBracket(bracket, error)) {
        store_.setOrderStatus(bracket.orderRef, "comm_error", error, finishError);
        store_.finish(proposal.id, false, error, finishError);
        return refuse("Nie udało się przekazać zlecenia do IBKR: " + error);
    }
    // Brak potwierdzenia zapisu „ordered” nie cofa wysyłki; stan zleceń
    // i tak jest odtwarzany z IBKR po ponownym połączeniu.
    store_.finish(proposal.id, true, "Zlecenie przekazane do IBKR.", finishError);

    return {
        true,
        "Zlecenie przekazano do IBKR (" + bracket.orderRef + ", ilość " +
            OrderSizing::formatNumber(sizing.quantity, 4) +
            "). To jeszcze NIE oznacza realizacji – poczekaj na "
            "potwierdzenie z IBKR."};
}
