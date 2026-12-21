#pragma once

#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <commctrl.h>

#include <string>
#include <vector>

#include "RealTradeFilter.h"

/**
 * Widok „Rzeczywisty handel”: lista filtrów rzeczywistych transakcji
 * z możliwością dodawania, edycji oraz włączania i wyłączania.
 * Widok nie składa zleceń – służy wyłącznie do konfiguracji filtrów.
 */
class RealTradingPage {
public:
    /**
     * Tworzy kontrolki widoku (Front).
     * @param instance Instancja aplikacji Windows.
     * @param parent Okno nadrzędne.
     * @return true, jeśli wszystkie kontrolki utworzono poprawnie.
     */
    bool create(HINSTANCE instance, HWND parent);

    /**
     * Pokazuje widok i pobiera aktualną listę filtrów z API.
     */
    void open();

    /**
     * Ukrywa widok.
     */
    void close();

    /**
     * @return true, jeśli widok jest aktualnie widoczny.
     */
    bool isVisible() const;

    /**
     * Obsługuje przyciski widoku.
     * @param controlId Identyfikator kontrolki.
     * @param notificationCode Kod powiadomienia Windows.
     * @return true, jeśli komunikat należał do tego widoku.
     */
    bool handleCommand(int controlId, int notificationCode);

    /**
     * Otwiera edycję po dwukrotnym kliknięciu wiersza.
     * @param notification Powiadomienie kontrolki listy.
     * @return true, jeśli powiadomienie należało do tabeli filtrów.
     */
    bool handleNotify(const NMHDR* notification);

    /**
     * Dopasowuje kontrolki do rozmiaru okna.
     */
    void positionControls();

private:
    /**
     * Pobiera filtry z API i wypełnia tabelę (mix).
     */
    void refreshFilters();

    /**
     * Zwraca filtr zaznaczony w tabeli.
     * @return Wskaźnik na filtr albo nullptr, gdy nic nie zaznaczono.
     */
    const RealTradeFilter* selectedFilter() const;

    /**
     * Otwiera edytor dla nowego (nullptr) lub istniejącego filtra
     * i zapisuje wynik w API (Backend).
     */
    void editFilter(const RealTradeFilter* existing);

    /**
     * Włącza lub wyłącza zaznaczony filtr po potwierdzeniu użytkownika.
     */
    void toggleSelectedFilter();

    /**
     * Pokazuje komunikat w pasku stanu widoku (Front).
     */
    void setStatus(const std::string& text);

    HINSTANCE instance_ = nullptr;
    HWND parent_ = nullptr;
    HWND titleLabel_ = nullptr;
    HWND infoLabel_ = nullptr;
    HWND addButton_ = nullptr;
    HWND editButton_ = nullptr;
    HWND toggleButton_ = nullptr;
    HWND refreshButton_ = nullptr;
    HWND statusLabel_ = nullptr;
    HWND filterList_ = nullptr;
    std::vector<RealTradeFilter> filters_;
    bool visible_ = false;
};
