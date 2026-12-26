#include <cstdlib>

#include "CandleComparisonPage.h"

/**
 * Sprawdza kolory różnic oraz udział szerokości kolumn zestawienia.
 */
int main() {
    if (candleComparisonColorForSign(1) != RGB(0, 128, 0) ||
        candleComparisonColorForSign(-1) != RGB(200, 0, 0) ||
        candleComparisonColorForSign(0) != RGB(80, 80, 80)) {
        return EXIT_FAILURE;
    }

    int totalWidthWeight = 0;
    for (std::size_t index = 0;
         index < candleComparisonColumnWidthWeights.size(); ++index) {
        totalWidthWeight += candleComparisonColumnWidthWeights[index];
        if (index > 0 &&
            candleComparisonColumnWidthWeights[0] <=
                candleComparisonColumnWidthWeights[index]) {
            return EXIT_FAILURE;
        }
    }
    if (totalWidthWeight != 1000) {
        return EXIT_FAILURE;
    }

    return EXIT_SUCCESS;
}
