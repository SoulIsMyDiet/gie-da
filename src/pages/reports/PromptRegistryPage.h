#pragma once

#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <commctrl.h>

#include <cstdint>
#include <string>
#include <vector>

#include "CandleHistoryClient.h"

/**
 * Wyświetla algorytmy i zarządza przypisanymi do nich promptami.
 */
class PromptRegistryPage {
public:
    /**
     * Przygotowuje rejestr promptów algorytmów albo weryfikacji.
     * @param promptType Rodzaj rejestru używany przez lokalne API.
     * @param title Tytuł wyświetlany nad tabelą.
     */
    PromptRegistryPage(std::string promptType, std::wstring title);

    /**
     * Tworzy przyciski i tabelę dla widoku promptów.
     * @param instance Instancja aplikacji Windows.
     * @param parent Okno nadrzędne kontrolek rejestru.
     * @return true, jeśli wszystkie kontrolki utworzono poprawnie.
     */
    bool create(HINSTANCE instance, HWND parent);

    /**
     * Pokazuje rejestr i pobiera najnowsze przypisania promptów.
     */
    void open();

    /**
     * Ukrywa rejestr i zamyka jego okno edycji, jeśli jest otwarte.
     */
    void close();

    /**
     * Sprawdza widoczność rejestru.
     * @return true, jeśli rejestr jest aktualnie widoczny.
     */
    bool isVisible() const;

    /**
     * Obsługuje przyciski dodawania i zmiany przypisania promptu.
     * @param controlId Identyfikator kontrolki.
     * @param notificationCode Kod powiadomienia Windows.
     * @return true, jeśli komunikat należał do tego widoku.
     */
    bool handleCommand(int controlId, int notificationCode);

    /**
     * Otwiera edycję po kliknięciu ID promptu w tabeli.
     * @param notification Powiadomienie kontrolki listy.
     * @return true, jeśli powiadomienie należało do tabeli rejestru.
     */
    bool handleNotify(const NMHDR* notification);

    /**
     * Dopasowuje tabelę i przyciski do aktualnego rozmiaru okna.
     */
    void positionControls();

private:
    enum class ModalMode {
        None,
        EditPrompt,
        AssignVersion
    };

    /**
     * Wypełnia tabelę świeżymi danymi z lokalnego API.
     */
    void refreshRegistry();

    /**
     * Otwiera edytor dla wskazanego promptu albo pustego nowego wpisu.
     * W rejestrze weryfikacji nowy wpis to nowa rodzina promptów w wersji 1.0.
     */
    void openPromptEditor(std::uint64_t promptId);

    /**
     * Otwiera edytor wersji; zapis tworzy nową wersję, nie zmienia starej.
     */
    void openVerificationVersionEditor(const VerificationPromptRow& row);

    /**
     * Otwiera edytor wersji przypisanej do zaznaczonej pary algorytm + AI.
     */
    void editSelectedVerificationPrompt();

    /**
     * Otwiera okno wyboru wersji promptu dla zaznaczonej pary algorytm + AI.
     * Lista zawiera wyłącznie wersje tej pary; po zatwierdzeniu wybrana
     * wersja jest przypisywana, a tabela odświeżana.
     */
    void assignSelectedVersion();

    /**
     * Tworzy okno modalne i obsługuje jego pętlę komunikatów.
     */
    void runModalWindow();

    /**
     * Obsługuje komunikaty okna edytora lub wyboru promptu.
     */
    static LRESULT CALLBACK modalWindowProcedure(
        HWND window, UINT message, WPARAM wParam, LPARAM lParam);

    /**
     * Zamyka okno modalne i przywraca aktywność okna głównego.
     */
    void closeModalWindow();

    HINSTANCE instance_ = nullptr;
    HWND parent_ = nullptr;
    HWND titleLabel_ = nullptr;
    HWND addPromptButton_ = nullptr;
    HWND editPromptButton_ = nullptr;
    HWND assignPromptButton_ = nullptr;
    HWND algorithmList_ = nullptr;
    HWND modalWindow_ = nullptr;
    HWND modalText_ = nullptr;
    HWND modalAssignCheck_ = nullptr;
    HWND modalVersionList_ = nullptr;
    std::vector<VerificationPromptVersionChoice> modalChoices_;
    std::string promptType_;
    std::wstring title_;
    std::wstring modalTitle_;
    std::string modalInitialContent_;
    PromptRegistryData registry_;
    ModalMode modalMode_ = ModalMode::None;
    std::uint64_t modalPromptId_ = 0;
    VerificationPromptRow modalBaseRow_;
    bool modalHasBaseVersion_ = false;
    bool modalAssignToPair_ = true;
    bool modalConfirmed_ = false;
    bool visible_ = false;
};
