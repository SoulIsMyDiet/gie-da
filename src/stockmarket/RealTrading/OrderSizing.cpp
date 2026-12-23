#include "OrderSizing.h"

#include <algorithm>
#include <cmath>
#include <cstdio>

namespace {

constexpr double epsilon = 1e-9;

/**
 * Zaokrągla do 10 miejsc, aby usunąć szum zmiennoprzecinkowy (np. 1.1000500001).
 */
double cleanPrice(double value) {
    return std::round(value * 1e10) / 1e10;
}

} // namespace

std::string OrderSizing::formatNumber(double value, int decimals) {
    char buffer[64];
    std::snprintf(buffer, sizeof(buffer), "%.*f", decimals, value);
    return buffer;
}

SizingResult OrderSizing::computeQuantity(const SizingInput& input) {
    SizingResult result;
    const bool valid = std::isfinite(input.amountPln) &&
        std::isfinite(input.plnPerCurrencyUnit) &&
        std::isfinite(input.price) && std::isfinite(input.multiplier) &&
        input.amountPln > 0.0 && input.plnPerCurrencyUnit > 0.0 &&
        input.price > 0.0 && input.multiplier > 0.0;
    if (!valid) {
        result.message =
            "Nie można przeliczyć kwoty: brak ceny, kursu PLN lub "
            "mnożnika kontraktu.";
        return result;
    }
    if (!(input.sizeIncrement > 0.0) || !(input.minimumSize >= 0.0) ||
        !std::isfinite(input.sizeIncrement) ||
        !std::isfinite(input.minimumSize)) {
        result.message =
            "Brak minimalnej wielkości lub kroku ilości z kontraktu IBKR.";
        return result;
    }

    // Wartość jednej jednostki (lub kontraktu) w PLN.
    const double unitValuePln =
        input.price * input.multiplier * input.plnPerCurrencyUnit;
    const double rawQuantity = input.amountPln / unitValuePln;
    // Instrument bez ułamków: krok i minimum zaokrąglamy W GÓRĘ do liczby
    // całkowitej (to wymagania, nie ilość), a samą ilość zawsze w DÓŁ.
    const double increment = input.fractionalAllowed
        ? input.sizeIncrement
        : std::max(1.0, std::ceil(input.sizeIncrement - epsilon));
    const double minimumSize = input.fractionalAllowed
        ? input.minimumSize
        : std::ceil(input.minimumSize - epsilon);
    const double steps = std::floor(rawQuantity / increment + epsilon);
    const double quantity = steps * increment;
    const double minimumQuantity = std::max(minimumSize, increment);
    result.minimumAmountPln = minimumQuantity * unitValuePln;

    if (quantity + epsilon < minimumQuantity) {
        result.message =
            "Kwota " + formatNumber(input.amountPln, 2) +
            " PLN jest za mała dla tego instrumentu. Minimalne zlecenie to " +
            formatNumber(minimumQuantity, 4) + " (ok. " +
            formatNumber(result.minimumAmountPln, 2) +
            " PLN). Kwota nie zostanie automatycznie zwiększona.";
        return result;
    }
    result.ok = true;
    result.quantity = cleanPrice(quantity);
    result.notionalPln = quantity * unitValuePln;
    result.message =
        "Ilość: " + formatNumber(result.quantity, 4) + ", wartość ok. " +
        formatNumber(result.notionalPln, 2) + " PLN.";
    return result;
}

double OrderSizing::computeEntryLimit(
    TradeDirection direction, const LiveQuote& quote, double bufferFraction) {
    const double tick = quote.minTick;
    if (!(tick > 0.0) || !std::isfinite(tick) ||
        !(bufferFraction >= 0.0) || bufferFraction > 0.05) {
        return 0.0;
    }
    if (direction == TradeDirection::Long) {
        if (!quote.askAvailable || !(quote.ask > 0.0)) {
            return 0.0;
        }
        const double limit = quote.ask * (1.0 + bufferFraction);
        return cleanPrice(std::ceil(limit / tick - epsilon) * tick);
    }
    if (!quote.bidAvailable || !(quote.bid > 0.0)) {
        return 0.0;
    }
    const double limit = quote.bid * (1.0 - bufferFraction);
    const double rounded = std::floor(limit / tick + epsilon) * tick;
    return rounded > 0.0 ? cleanPrice(rounded) : 0.0;
}

double OrderSizing::plnPerUnit(
    const std::string& currency, const MidPriceLookup& mid) {
    if (currency == "PLN") {
        return 1.0;
    }
    if (!mid) {
        return 0.0;
    }
    if (currency == "USD") {
        return mid("USD/PLN");
    }
    if (currency == "EUR") {
        return mid("EUR/PLN");
    }
    if (currency == "MXN" || currency == "JPY") {
        const double usdPln = mid("USD/PLN");
        const double usdOther = mid("USD/" + currency);
        return usdPln > 0.0 && usdOther > 0.0 ? usdPln / usdOther : 0.0;
    }
    return 0.0;
}
