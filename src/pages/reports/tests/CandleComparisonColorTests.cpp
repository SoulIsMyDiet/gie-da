#include <cstdlib>

#include "CandleComparisonPage.h"

/**
 * Sprawdza kolory różnic dodatnich, ujemnych i równych zeru.
 */
int main() {
    if (candleComparisonColorForSign(1) != RGB(0, 128, 0) ||
        candleComparisonColorForSign(-1) != RGB(200, 0, 0) ||
        candleComparisonColorForSign(0) != RGB(80, 80, 80)) {
        return EXIT_FAILURE;
    }
    return EXIT_SUCCESS;
}
