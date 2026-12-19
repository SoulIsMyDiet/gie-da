#pragma once

#define WIN32_LEAN_AND_MEAN
#include <windows.h>

#include "DetailsPainter.h"
#include "TransactionDetailsModel.h"

// Front
/**
 * Rysuje wykres świecowy M1 przebiegu transakcji w GDI.
 * Geometrię (skalę cen i czasu) liczy TransactionChartLayout.
 * Nie tworzy sztucznych świec: przy braku danych wyświetla komunikat.
 */
class TransactionChartRenderer {
public:
    /**
     * Rysuje wykres w prostokącie o podanej wysokości na bieżącej pozycji.
     * @param painter Pomocnik układu strony (przesuwa pozycję w dół).
     * @param details Dane transakcji ze świecami i poziomami.
     * @param chartHeight Wysokość wykresu w pikselach.
     */
    static void draw(
        DetailsPainter& painter, const TransactionDetails& details,
        int chartHeight);
};
