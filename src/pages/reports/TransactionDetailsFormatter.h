#pragma once

#include <cstdint>
#include <optional>
#include <string>

#include "TransactionChartLayout.h"
#include "TransactionDetailsModel.h"

/**
 * Znak wartości liczbowej, używany do doboru koloru wyniku.
 */
enum class ValueTone {
    Missing,
    Positive,
    Negative,
    Neutral
};

// Backend
/**
 * Czyste funkcje przygotowujące dane szczegółów transakcji do wyświetlenia.
 * Nie korzystają z Windows API, więc można je testować w izolacji.
 */
namespace TransactionDetailsFormatter {

/**
 * Zamienia brakującą (pustą) wartość na napis "brak".
 * Dzięki temu brak danych nigdy nie jest pokazywany jako zero.
 * @param value Tekst z odpowiedzi API.
 * @return Niezmieniony tekst albo "brak".
 */
std::string displayValue(const std::string& value);

/**
 * Tłumaczy kierunek transakcji ("long"/"short") na zapis wyświetlany.
 * @param direction Kierunek zapisany w bazie.
 * @return "LONG", "SHORT", inna wartość wielkimi literami albo "brak".
 */
std::string directionLabel(const std::string& direction);

/**
 * Tłumaczy status transakcji z bazy na polską nazwę.
 * @param status Status zapisany w bazie ("awaiting", "in progress", "closed").
 * @return Polska nazwa; nieznany status jest zwracany bez zmian.
 */
std::string statusLabel(const std::string& status);

/**
 * Tłumaczy ustaloną przyczynę zakończenia transakcji.
 * @param exitReason "take_profit", "stop_loss" lub pusty tekst.
 * @return Polska nazwa albo "nieustalona" dla pustej wartości.
 */
std::string exitReasonLabel(const std::string& exitReason);

/**
 * Tłumaczy decyzję AI ("accept"/"decline"/inna) na zapis wyświetlany.
 * @param decision Decyzja zapisana w bazie.
 * @return Wielkie litery albo "brak".
 */
std::string decisionLabel(const std::string& decision);

/**
 * Odczytuje liczbę z tekstu.
 * @param text Tekst z odpowiedzi API.
 * @param value Otrzymuje liczbę.
 * @return false, gdy tekst jest pusty lub nie jest w całości liczbą.
 */
bool parseNumber(const std::string& text, double& value);

/**
 * Określa znak wartości liczbowej (kolor wyniku).
 * @param text Wartość z odpowiedzi API.
 * @return Missing dla braku/niepoprawnej liczby, Neutral dla zera.
 */
ValueTone toneOf(const std::string& text);

/**
 * Buduje poziomy cenowe (wejście, TP, SL) widoczne na wykresie.
 * Poziom, którego nie ma w bazie, nie jest uwzględniany.
 * @param details Dane transakcji.
 * @return Struktura z flagami obecności poziomów.
 */
ChartLevels buildChartLevels(const TransactionDetails& details);

/**
 * Wyznacza czas otwarcia świecy związanej z danym znacznikiem.
 * W bazie zapisany jest KONIEC świecy, więc otwarcie to o minutę wcześniej.
 * @param endEpochText Czas końca świecy (sekundy UTC) jako tekst.
 * @return Czas otwarcia świecy albo nullopt, gdy brak wartości.
 */
std::optional<std::int64_t> candleOpenFromEndEpoch(
    const std::string& endEpochText);

/**
 * Sprawdza, czy decyzja AI dotyczy aktualnie oglądanej transakcji.
 * @param decision Decyzja AI.
 * @return true, gdy decyzja została wykorzystana przez tę transakcję.
 */
bool isUsedDecision(const TransactionAIDecision& decision);

}  // namespace TransactionDetailsFormatter
