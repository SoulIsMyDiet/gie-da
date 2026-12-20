#pragma once

#include <set>
#include <string>

#include "DetailsPainter.h"
#include "TransactionDetailsModel.h"

// Front
/**
 * Rysowanie poszczególnych sekcji karty transakcji (A-H).
 * Każda funkcja dokłada swoją sekcję pod dotychczasową zawartością
 * i nie zmienia danych: tylko je prezentuje.
 */
namespace TransactionDetailsSections {

/** A. Nagłówek: identyfikatory, czasy, status i najważniejsze wartości. */
void drawHeader(DetailsPainter& painter, const TransactionDetails& details);

/**
 * B. Wykres przebiegu transakcji.
 * @param chartHeight Wysokość wykresu w pikselach bazowych (przed skalowaniem).
 */
void drawChart(
    DetailsPainter& painter, const TransactionDetails& details,
    int chartHeight = 300);

/** C. Parametry transakcji i TP/SL. */
void drawParameters(
    DetailsPainter& painter, const TransactionDetails& details);

/** D. Sygnał źródłowy oraz inne transakcje tego sygnału. */
void drawSignal(
    DetailsPainter& painter, const TransactionDetails& details,
    const std::set<std::string>& expanded);

/** E. Weryfikacja AI (wszystkie decyzje i próby). */
void drawAIVerification(
    DetailsPainter& painter, const TransactionDetails& details,
    const std::set<std::string>& expanded);

/** F. Statystyki i potencjał sygnału (20 i 60 minut). */
void drawPotential(
    DetailsPainter& painter, const TransactionDetails& details);

/** G. Porównanie wariantów TP/SL. */
void drawVariants(
    DetailsPainter& painter, const TransactionDetails& details);

/** H. Dane techniczne (domyślnie zwinięte). */
void drawTechnical(
    DetailsPainter& painter, const TransactionDetails& details,
    const std::set<std::string>& expanded);

}  // namespace TransactionDetailsSections
