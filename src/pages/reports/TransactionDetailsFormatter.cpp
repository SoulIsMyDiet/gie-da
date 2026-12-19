#include "TransactionDetailsFormatter.h"

#include <algorithm>
#include <cctype>
#include <cerrno>
#include <cmath>
#include <cstdlib>

namespace TransactionDetailsFormatter {

namespace {

/**
 * Zamienia tekst ASCII na wielkie litery.
 */
std::string toUpper(std::string text) {
    std::transform(
        text.begin(), text.end(), text.begin(), [](unsigned char character) {
            return static_cast<char>(std::toupper(character));
        });
    return text;
}

}  // namespace

std::string displayValue(const std::string& value) {
    return value.empty() ? "brak" : value;
}

std::string directionLabel(const std::string& direction) {
    return direction.empty() ? "brak" : toUpper(direction);
}

std::string statusLabel(const std::string& status) {
    if (status == "awaiting") {
        return "Oczekująca";
    }
    if (status == "in progress") {
        return "W toku";
    }
    if (status == "closed") {
        return "Zamknięta";
    }
    return displayValue(status);
}

std::string exitReasonLabel(const std::string& exitReason) {
    if (exitReason == "take_profit") {
        return "Take Profit";
    }
    if (exitReason == "stop_loss") {
        return "Stop Loss";
    }
    return exitReason.empty() ? "nieustalona" : exitReason;
}

std::string decisionLabel(const std::string& decision) {
    return decision.empty() ? "brak" : toUpper(decision);
}

bool parseNumber(const std::string& text, double& value) {
    if (text.empty()) {
        return false;
    }
    errno = 0;
    char* end = nullptr;
    const double parsed = std::strtod(text.c_str(), &end);
    if (end == text.c_str() || *end != '\0' || errno == ERANGE ||
        !std::isfinite(parsed)) {
        return false;
    }
    value = parsed;
    return true;
}

ValueTone toneOf(const std::string& text) {
    double number = 0.0;
    if (!parseNumber(text, number)) {
        return ValueTone::Missing;
    }
    if (number > 0.0) {
        return ValueTone::Positive;
    }
    if (number < 0.0) {
        return ValueTone::Negative;
    }
    return ValueTone::Neutral;
}

ChartLevels buildChartLevels(const TransactionDetails& details) {
    ChartLevels levels;
    levels.hasEntry = parseNumber(details.value("open_price"), levels.entry);
    levels.hasTakeProfit =
        parseNumber(details.value("take_profit"), levels.takeProfit);
    levels.hasStopLoss =
        parseNumber(details.value("stop_loss"), levels.stopLoss);
    return levels;
}

std::optional<std::int64_t> candleOpenFromEndEpoch(
    const std::string& endEpochText) {
    double epoch = 0.0;
    if (!parseNumber(endEpochText, epoch) || epoch < 60.0) {
        return std::nullopt;
    }
    return static_cast<std::int64_t>(epoch) - 60;
}

bool isUsedDecision(const TransactionAIDecision& decision) {
    return decision.usedByThisTransaction;
}

}  // namespace TransactionDetailsFormatter
