#pragma once

#define WIN32_LEAN_AND_MEAN
#include <windows.h>

#include "TransactionDetailsModel.h"

/**
 * Mix: modalne okno z wykresem przebiegu transakcji.
 *
 * Okno blokuje okno nadrzędne do chwili zamknięcia, a po zamknięciu
 * zwraca sterowanie do szczegółów tej samej transakcji. Wykres jest
 * rysowany tym samym kodem co wcześniej (drawChart), zmienia się tylko
 * miejsce prezentacji. Rozmiar wykresu dopasowuje się do rozmiaru okna.
 */
class TransactionChartModal {
public:
    /**
     * Otwiera okno i czeka na jego zamknięcie (pętla komunikatów).
     * Błąd utworzenia okna jest zgłaszany komunikatem; funkcja nie rzuca
     * wyjątków.
     * @param instance Instancja aplikacji Windows.
     * @param parent Okno nadrzędne (zostanie zablokowane na czas działania).
     * @param details Dane transakcji, której wykres ma być pokazany.
     */
    static void show(
        HINSTANCE instance, HWND parent, const TransactionDetails& details);

private:
    /** Rejestruje klasę okna (wielokrotne wywołanie jest bezpieczne). */
    static bool registerWindowClass(HINSTANCE instance);

    /** Procedura okna: rysowanie, minimalny rozmiar i zamykanie. */
    static LRESULT CALLBACK windowProcedure(
        HWND window, UINT message, WPARAM wParam, LPARAM lParam);

    /** Rysuje wykres w całym obszarze klienta okna. */
    static void paint(HWND window, const TransactionDetails& details);
};
