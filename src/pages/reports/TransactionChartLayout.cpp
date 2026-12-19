#include "TransactionChartLayout.h"

#include <algorithm>
#include <cmath>

TransactionChartLayout::TransactionChartLayout(
    const std::vector<TransactionCandle>& candles,
    const ChartLevels& levels,
    int plotWidth,
    int plotHeight)
    : candles_(candles), plotWidth_(plotWidth), plotHeight_(plotHeight) {
    if (candles_.empty()) {
        return;
    }
    firstEpoch_ = candles_.front().openEpochUtc;
    lastEpoch_ = candles_.back().openEpochUtc;

    double low = candles_.front().low;
    double high = candles_.front().high;
    for (const TransactionCandle& candle : candles_) {
        low = std::min(low, candle.low);
        high = std::max(high, candle.high);
    }
    const auto include = [&](bool present, double value) {
        if (present) {
            low = std::min(low, value);
            high = std::max(high, value);
        }
    };
    include(levels.hasEntry, levels.entry);
    include(levels.hasTakeProfit, levels.takeProfit);
    include(levels.hasStopLoss, levels.stopLoss);

    // Margines 5% oraz minimalna rozpiętość chronią przed dzieleniem przez zero
    // przy płaskich danych.
    double span = high - low;
    if (span <= 0.0) {
        span = std::max(std::abs(high) * 0.001, 0.0001);
    }
    priceMin_ = low - span * 0.05;
    priceMax_ = high + span * 0.05;
}

bool TransactionChartLayout::isDrawable() const {
    return !candles_.empty() && plotWidth_ > 0 && plotHeight_ > 0;
}

double TransactionChartLayout::priceMin() const {
    return priceMin_;
}

double TransactionChartLayout::priceMax() const {
    return priceMax_;
}

int TransactionChartLayout::yForPrice(double price) const {
    if (!isDrawable()) {
        return 0;
    }
    const double ratio = (priceMax_ - price) / (priceMax_ - priceMin_);
    const int y = static_cast<int>(std::lround(ratio * (plotHeight_ - 1)));
    return std::clamp(y, 0, plotHeight_ - 1);
}

double TransactionChartLayout::slotWidth() const {
    if (candles_.empty() || plotWidth_ <= 0) {
        return 1.0;
    }
    // Oś czasu jest liniowa: jedna minuta = jeden slot, także gdy w danych
    // brakuje świec (luki pozostają widoczne).
    const double minutes =
        static_cast<double>(lastEpoch_ - firstEpoch_) / 60.0 + 1.0;
    return std::max(1.0, static_cast<double>(plotWidth_) / minutes);
}

int TransactionChartLayout::bodyWidth() const {
    const int width = static_cast<int>(slotWidth() * 0.7);
    return std::max(1, width);
}

int TransactionChartLayout::xForEpoch(std::int64_t epochUtc) const {
    if (!isDrawable()) {
        return 0;
    }
    const double minutesFromStart =
        static_cast<double>(epochUtc - firstEpoch_) / 60.0;
    const double x = (minutesFromStart + 0.5) * slotWidth();
    return std::clamp(static_cast<int>(std::lround(x)), 0, plotWidth_ - 1);
}
