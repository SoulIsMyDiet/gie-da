#pragma once

#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <commctrl.h>

#include <cstdint>
#include <set>
#include <string>
#include <utility>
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
     * Obsługuje przyciski rejestru promptów i masowego przypisywania wersji.
     * @param controlId Identyfikator kontrolki.
     * @param notificationCode Kod powiadomienia Windows.
     * @return true, jeśli komunikat należał do tego widoku.
     */
    bool handleCommand(int controlId, int notificationCode);

    /**
     * Obsługuje kliknięcia w tabeli i zmiany checkboxów par.
     * @param notification Powiadomienie kontrolki listy.
     * @return true, jeśli powiadomienie zostało obsłużone przez rejestr.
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
     * Otwiera wybór wersji dla zaznaczonych par tej samej rodziny promptu.
     * Po zatwierdzeniu serwer przypisuje ją atomowo wszystkim wskazanym parom.
     */
    void assignSelectedVersions();

    /**
     * Zaznacza albo odznacza checkboxy wszystkich wierszy widocznej listy.
     * @param checked true zaznacza wszystkie wiersze, false je odznacza.
     */
    void setAllVerificationRowsChecked(bool checked);

    /**
     * Odczytuje checkboxy listy do zbioru identyfikatorów par.
     */
    void synchronizeSelectedVerificationPairs();

    /**
     * Odświeża licznik zaznaczenia i dostępność przycisku przypisywania.
     */
    void updateSelectionStatus();

    /**
     * Zwraca zaznaczone wiersze w kolejności widocznej na liście.
     * @return Kopie danych wszystkich zaznaczonych par.
     */
    std::vector<VerificationPromptRow> selectedVerificationRows() const;

    /**
     * Sprawdza, czy wszystkie pary wskazują tę samą rodzinę promptu.
     * @param rows Wiersze zaznaczonych par.
     * @return true, gdy każda para ma identyczne, dodatnie ID rodziny.
     */
    bool selectedPairsSharePromptFamily(
        const std::vector<VerificationPromptRow>& rows) const;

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
    HWND selectAllButton_ = nullptr;
    HWND deselectAllButton_ = nullptr;
    HWND selectionCountLabel_ = nullptr;
    HWND algorithmList_ = nullptr;
    HWND modalWindow_ = nullptr;
    HWND modalText_ = nullptr;
    HWND modalAssignCheck_ = nullptr;
    HWND modalVersionList_ = nullptr;
    std::vector<VerificationPromptVersionChoice> modalChoices_;
    std::vector<VerificationPromptRow> modalAssignmentRows_;
    std::set<std::pair<std::uint64_t, std::string>>
        selectedVerificationPairs_;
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
    bool suppressSelectionNotifications_ = false;
    bool visible_ = false;
};
