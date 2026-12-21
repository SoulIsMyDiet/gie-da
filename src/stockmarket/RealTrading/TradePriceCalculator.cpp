#include "TradePriceCalculator.h"

#include <cmath>

QuoteStatus TradePriceCalculator::evaluateQuote(
    const LiveQuote& quote, std::int64_t nowUtcMs,
    std::int64_t maximumAgeMs) {
    if (!quote.bidAvailable || !quote.askAvailable ||
        quote.receivedAtUtcMs <= 0) {
        return QuoteStatus::Unavailable;
    }
    if (!std::isfinite(quote.bid) || !std::isfinite(quote.ask) ||
        quote.bid <= 0.0 || quote.ask <= 0.0 || quote.ask < quote.bid) {
        return QuoteStatus::Invalid;
    }
    // Opóźnione dane blokują decyzję niezależnie od ich wieku.
    if (quote.delayed) {
        return QuoteStatus::Delayed;
    }
    // Znacznik czasu z przyszłości (rozjazd zegarów) też uznajemy za nieświeży.
    const std::int64_t age = nowUtcMs - quote.receivedAtUtcMs;
    if (age < 0 || age > maximumAgeMs) {
        return QuoteStatus::Stale;
    }
    if (!std::isfinite(quote.minTick) || quote.minTick <= 0.0) {
        return QuoteStatus::UnknownTick;
    }
    return QuoteStatus::Ok;
}

std::string TradePriceCalculator::describeStatus(QuoteStatus status) {
    switch (status) {
    case QuoteStatus::Ok:
        return "Dane rynkowe aktualne.";
    case QuoteStatus::Unavailable:
        return "Brak aktualnych danych bid/ask z IBKR.";
    case QuoteStatus::Delayed:
        return "Dane z IBKR są opóźnione – zlecenie zablokowane.";
    case QuoteStatus::Stale:
        return "Dane rynkowe są nieaktualne.";
    case QuoteStatus::Invalid:
        return "Otrzymano nieprawidłowe ceny bid/ask.";
    case QuoteStatus::UnknownTick:
        return "Brak minimalnego kroku ceny kontraktu z IBKR.";
    }
    return "Nieznany stan danych rynkowych.";
}

double TradePriceCalculator::roundToTick(double price, double tick) {
    const double ticks = std::round(price / tick);
    // Zaokrąglenie do 10 miejsc usuwa szum binarny (np. 0.30000000000000004).
    return std::round(ticks * tick * 1e10) / 1e10;
}

bool TradePriceCalculator::levelsAreConsistent(
    TradeDirection direction, const MarketLevels& levels) {
    if (levels.entryPrice <= 0.0 || levels.takeProfit <= 0.0 ||
        levels.stopLoss <= 0.0) {
        return false;
    }
    if (direction == TradeDirection::Long) {
        return levels.stopLoss < levels.entryPrice &&
               levels.entryPrice < levels.takeProfit;
    }
    return levels.takeProfit < levels.entryPrice &&
           levels.entryPrice < levels.stopLoss;
}

bool TradePriceCalculator::computeLevels(
    const RealTradeProposal& proposal, const LiveQuote& quote,
    MarketLevels& levels, std::string& error) {
    error.clear();
    const double tick = quote.minTick;
    if (!std::isfinite(tick) || tick <= 0.0) {
        error = "Nieznany minimalny krok ceny.";
        return false;
    }
    if (!(proposal.takeProfitDistance > 0.0) ||
        !(proposal.stopLossDistance > 0.0)) {
        error = "Odległości TP/SL z symulacji są nieprawidłowe.";
        return false;
    }
    const bool isLong = proposal.direction == TradeDirection::Long;
    MarketLevels result;
    result.entryPrice = roundToTick(isLong ? quote.ask : quote.bid, tick);
    result.takeProfit = roundToTick(
        isLong ? result.entryPrice + proposal.takeProfitDistance
               : result.entryPrice - proposal.takeProfitDistance,
        tick);
    result.stopLoss = roundToTick(
        isLong ? result.entryPrice - proposal.stopLossDistance
               : result.entryPrice + proposal.stopLossDistance,
        tick);
    if (!levelsAreConsistent(proposal.direction, result)) {
        error = "Przeliczone poziomy TP/SL są nieprawidłowe względem ceny wejścia.";
        return false;
    }
    levels = result;
    return true;
}
