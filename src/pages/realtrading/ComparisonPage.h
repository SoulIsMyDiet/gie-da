#pragma once

#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <commctrl.h>

#include <string>
#include <vector>

#include "ComparisonModels.h"

/**
 * Widok „Porównanie LIVE / Symulacja”: zestawia każdą transakcję rzeczywistą
 * z jej odpowiednikiem symulowanym (powiązanie po ID sygnału i transakcji).
 * Widok tylko odczytuje dane – nie składa zleceń i nie zmienia symulacji.
 */
class ComparisonPage {
public:
    /**
     * Tworzy kontrolki widoku (Front).
     * @param instance Instancja aplikacji Windows.
     * @param parent Okno nadrzędne.
     * @return true, jeśli wszystkie kontrolki utworzono poprawnie.
     */
    bool create(HINSTANCE instance, HWND parent);

    /** Pokazuje widok i pobiera dane z API (mix). */
    void open();

    /** Ukrywa widok. */
    void close();

    /** @return true, jeśli widok jest aktualnie widoczny. */
    bool isVisible() const;

    /**
     * Obsługuje przyciski „Filtruj” i „Wyczyść filtry”.
     * @param controlId Identyfikator kontrolki.
     * @param notificationCode Kod powiadomienia Windows.
     * @return true, jeśli komunikat należał do tego widoku.
     */
    bool handleCommand(int controlId, int notificationCode);

    /** Dopasowuje kontrolki do rozmiaru okna (Front). */
    void positionControls();

private:
    /** Odczytuje filtry z kontrolek (Backend). */
    ComparisonFilters readFilters() const;

    /** Przywraca domyślne wartości filtrów (Front). */
    void resetFilters();

    /** Pobiera dane z API i odświeża podsumowanie oraz tabelę (mix). */
    void refresh();

    /** Wypełnia pole podsumowania (Front). */
    void showSummary(const ComparisonTable& table);

    /** Wypełnia tabelę wierszami (Front). */
    void showRows(const ComparisonTable& table);

    /** Pokazuje komunikat w pasku stanu (Front). */
    void setStatus(const std::string& text);

    HINSTANCE instance_ = nullptr;
    HWND parent_ = nullptr;
    HWND titleLabel_ = nullptr;
    HWND summaryLabel_ = nullptr;
    HWND statusLabel_ = nullptr;
    HWND filterButton_ = nullptr;
    HWND resetButton_ = nullptr;
    HWND list_ = nullptr;
    // Pary: etykieta + kontrolka filtra, w kolejności wyświetlania.
    std::vector<std::pair<HWND, HWND>> filterControls_;
    HWND dateFromEdit_ = nullptr;
    HWND dateToEdit_ = nullptr;
    HWND algorithmEdit_ = nullptr;
    HWND productEdit_ = nullptr;
    HWND directionCombo_ = nullptr;
    HWND environmentCombo_ = nullptr;
    HWND statusCombo_ = nullptr;
    HWND resultCombo_ = nullptr;
    HWND slippageCombo_ = nullptr;
    bool visible_ = false;
};
