#pragma once

#include <cstdint>
#include <vector>

#include "TransactionDetailsModel.h"

// Backend
/**
 * Poziomy cenowe, które muszą zmieścić się na wykresie obok świec.
 * Wartość ma sens tylko, gdy odpowiadające jej pole `has*` jest true.
 */
struct ChartLevels {
    bool hasEntry = false;
    double entry = 0.0;
    bool hasTakeProfit = false;
    double takeProfit = 0.0;
    bool hasStopLoss = false;
    double stopLoss = 0.0;
};

/**
 * Czysta geometria wykresu świecowego transakcji (bez Windows API).
 * Przelicza cenę na współrzędną pionową i czas na poziomą w obrębie
 * prostokąta o zadanym rozmiarze. Zakres cen obejmuje wszystkie świece
 * ORAZ poziomy wejścia/TP/SL, aby linie nigdy nie wypadały poza wykres.
 */
class TransactionChartLayout {
public:
    /**
     * @param candles Świece M1 (rosnąco po czasie); mogą być puste.
     * @param levels Poziomy wejścia, TP i SL do uwzględnienia w skali.
     * @param plotWidth Szerokość obszaru wykresu w pikselach (> 0).
     * @param plotHeight Wysokość obszaru wykresu w pikselach (> 0).
     */
    TransactionChartLayout(
        const std::vector<TransactionCandle>& candles,
        const ChartLevels& levels,
        int plotWidth,
        int plotHeight);

    /** @return true, gdy jest co rysować (są świece i poprawny rozmiar). */
    bool isDrawable() const;

    /** @return Dolna granica osi cen (z marginesem). */
    double priceMin() const;

    /** @return Górna granica osi cen (z marginesem). */
    double priceMax() const;

    /**
     * Zamienia cenę na współrzędną Y (0 = góra wykresu).
     * @param price Cena instrumentu.
     * @return Współrzędna w pikselach, ograniczona do obszaru wykresu.
     */
    int yForPrice(double price) const;

    /**
     * Zamienia czas UTC na środek słupka świecy najbliższej temu czasowi.
     * @param epochUtc Czas w sekundach UTC.
     * @return Współrzędna X; wartość ograniczona do obszaru wykresu.
     */
    int xForEpoch(std::int64_t epochUtc) const;

    /** @return Szerokość jednego slotu świecy w pikselach (co najmniej 1). */
    double slotWidth() const;

    /** @return Szerokość korpusu świecy w pikselach (co najmniej 1). */
    int bodyWidth() const;

private:
    std::vector<TransactionCandle> candles_;
    int plotWidth_ = 0;
    int plotHeight_ = 0;
    double priceMin_ = 0.0;
    double priceMax_ = 1.0;
    std::int64_t firstEpoch_ = 0;
    std::int64_t lastEpoch_ = 0;
};
