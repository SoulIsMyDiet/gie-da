#pragma once

#define WIN32_LEAN_AND_MEAN
#include <windows.h>

#include <map>
#include <string>
#include <vector>

#include "CandleHistoryClient.h"
#include "RealTradeFilter.h"

/**
 * Okno modalne do tworzenia i edycji filtra rzeczywistych transakcji.
 * Kryteria wybiera się z tych samych list wartości co w widoku „Transakcje”.
 */
class RealTradeFilterEditorDialog {
public:
    /**
     * Pokazuje okno i czeka, aż użytkownik zapisze albo anuluje zmiany.
     * @param instance Instancja aplikacji Windows.
     * @param parent Okno nadrzędne (zostaje zablokowane na czas edycji).
     * @param options Opcje filtrów z API raportu transakcji.
     * @param filter Filtr do edycji; dla nowego filtra id == 0.
     *        Po zapisaniu zawiera wartości wpisane przez użytkownika.
     * @return true, jeśli użytkownik zatwierdził poprawny filtr.
     */
    static bool run(
        HINSTANCE instance, HWND parent,
        const std::map<std::string, std::vector<TransactionReportFilterOption>>&
            options,
        RealTradeFilter& filter);

private:
    RealTradeFilterEditorDialog(
        HWND parent,
        const std::map<std::string, std::vector<TransactionReportFilterOption>>&
            options,
        RealTradeFilter& filter);

    /**
     * Tworzy kontrolki okna (Front).
     * @return false, jeśli którakolwiek kontrolka się nie utworzyła.
     */
    bool createControls(HWND window, HINSTANCE instance);

    /**
     * Zapisuje zaznaczenie z listy do roboczej mapy kryteriów (Backend).
     */
    void storeCurrentSelection();

    /**
     * Wypełnia listę wartościami wskazanej kolumny i zaznacza wybrane (mix).
     */
    void showColumnOptions(std::size_t columnIndex);

    /**
     * Odświeża tekst podsumowania wszystkich wybranych kryteriów (Front).
     */
    void refreshSummary();

    /**
     * Sprawdza formularz i przenosi wartości do filtra (Backend).
     * @return true, jeśli dane są poprawne; w przeciwnym razie pokazuje błąd.
     */
    bool applyForm();

    /**
     * Obsługuje komunikaty okna edycji.
     */
    static LRESULT CALLBACK windowProcedure(
        HWND window, UINT message, WPARAM wParam, LPARAM lParam);

    HWND parent_ = nullptr;
    HWND window_ = nullptr;
    HWND nameEdit_ = nullptr;
    HWND ageEdit_ = nullptr;
    HWND amountEdit_ = nullptr;
    HWND columnCombo_ = nullptr;
    HWND valueList_ = nullptr;
    HWND summaryLabel_ = nullptr;
    const std::map<std::string, std::vector<TransactionReportFilterOption>>&
        options_;
    // Kolumny dostępne w edytorze (klucz API) w kolejności listy rozwijanej.
    std::vector<std::string> columnKeys_;
    std::map<std::string, std::vector<std::string>> workingCriteria_;
    std::size_t shownColumn_ = 0;
    RealTradeFilter& filter_;
    bool confirmed_ = false;
    bool finished_ = false;
};
