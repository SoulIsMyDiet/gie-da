#pragma once

#define WIN32_LEAN_AND_MEAN
#include <windows.h>

#include <string>
#include <functional>
#include <vector>
#include <map>

#include "CandleHistoryClient.h"

class SignalsPage {
public:
    ~SignalsPage();

    /**
     * Tworzy kontrolki filtrów, dat, tabeli i paginacji sygnałów.
     * @param instance Instancja aplikacji Windows.
     * @param parent Okno nadrzędne dla utworzonych kontrolek.
     * @return true, jeśli oba przyciski utworzono poprawnie.
     */
    bool create(HINSTANCE instance, HWND parent);

    /**
     * Otwiera widok, ładuje filtry i pobiera stronę sygnałów.
     */
    void open();

    /**
     * Zamyka widok i ukrywa jego przyciski paginacji.
     */
    void close();

    /**
     * Informuje, czy widok sygnałów jest aktualnie widoczny.
     */
    bool isVisible() const;

    /**
     * Pobiera i otwiera szczegóły wskazanego sygnału w istniejącym widoku.
     * @param signalId Dodatni identyfikator sygnału zapisany jako tekst.
     * @return true, jeśli identyfikator miał poprawny format i obsłużono żądanie.
     */
    bool openDetailsBySignalId(const std::string& signalId);

    /**
     * Pokazuje widok od razu ze szczegółami sygnału, bez przeładowania listy.
     * Dzięki temu lista sygnałów (filtry, strona) zachowuje swój stan.
     * @param signalId Dodatni identyfikator sygnału zapisany jako tekst.
     * @return true, jeśli identyfikator miał poprawny format.
     */
    bool openDetailsExternally(const std::string& signalId);

    /**
     * Zwraca ID sygnału, którego szczegóły są teraz widoczne.
     * @return ID sygnału albo pusty tekst, gdy widoczna jest lista.
     */
    std::string currentDetailsSignalId() const;

    /**
     * Ustawia obsługę przycisku Powrót w szczegółach sygnału.
     * @param handler Zwraca true, gdy sama obsłużyła powrót; false oznacza
     *        powrót lokalny (do listy sygnałów).
     */
    void setBackHandler(std::function<bool()> handler);

    /**
     * Ustawia obsługę kliknięcia linku do szczegółów transakcji.
     * @param handler Otrzymuje ID klikniętej transakcji.
     */
    void setOpenTransactionHandler(
        std::function<void(const std::string&)> handler);

    /**
     * Obsługuje filtry, generowanie raportu i zmianę strony.
     * @param controlId Identyfikator klikniętej kontrolki.
     * @param notificationCode Kod powiadomienia Windows.
     * @return true, jeśli komunikat należał do tego widoku.
     */
    bool handleCommand(int controlId, int notificationCode);

    /**
     * Rozmieszcza filtry, tabelę, szczegóły i przyciski paginacji.
     */
    void positionControls();

    /**
     * Rysuje tabelę sygnałów albo opis szczegółów wybranego sygnału.
     */
    void draw(HDC deviceContext, RECT& clientArea) const;

private:
    /**
     * Pobiera aktualną stronę sygnałów i aktualizuje stan widoku.
     */
    void loadCurrentPage();

    /**
     * Pobiera opcje list i wypełnia nimi multiselecty.
     * @return true, jeśli wszystkie listy zostały przygotowane.
     */
    bool loadFilterOptions();

    /**
     * Odczytuje zakres dat i zaznaczenia, po czym pobiera pierwszą stronę.
     */
    void generateReport();

    /**
     * Pokazuje lub ukrywa przyciski paginacji.
     */
    void updateControls();

    /**
     * Tworzy przycisk szczegółów dla każdego sygnału na bieżącej stronie.
     * @return true, jeśli utworzono wszystkie przyciski.
     */
    bool createDetailsButtons();

    /**
     * Pobiera wyniki dla wybranego sygnału i otwiera jego widok szczegółów.
     */
    void openDetails(std::size_t signalIndex);

    /**
     * Otwiera widok szczegółów dla wpisu pobranego z raportu sygnałów.
     */
    void openDetails(const SignalReportEntry& signal);

    /**
     * Czyści poprzedni widok szczegółów przed otwarciem kolejnego sygnału.
     */
    void resetDetails();

    /**
     * Tworzy niezależny przycisk i przewijany opis dla każdego wyniku AI.
     * @return true, jeśli wszystkie kontrolki zostały utworzone poprawnie.
     */
    bool createAIReasonControls();

    /**
     * Zwalnia przyciski i pola powodów utworzone dla szczegółów sygnału.
     */
    void destroyAIReasonControls();

    /**
     * Pobiera transakcje powiązane z sygnałem i tworzy przyciski do ich
     * szczegółów (maksymalnie maxTransactionLinks).
     * @param signalId Identyfikator sygnału.
     */
    void createTransactionLinkButtons(const std::string& signalId);

    /**
     * Usuwa przyciski linków do transakcji.
     */
    void destroyTransactionLinkButtons();

    /**
     * Rysuje czas, algorytm, wyniki, decyzje AI i wykres wybranego sygnału.
     */
    void drawDetails(HDC deviceContext, RECT& clientArea) const;

    /**
     * Rysuje wykres salda dla wybranego okna 20 albo 60 minut.
     * @param deviceContext Kontekst graficzny okna.
     * @param chartArea Obszar dostępny dla wykresu.
     */
    void drawPotentialChart(HDC deviceContext, RECT chartArea) const;

    HINSTANCE instance_ = nullptr;
    HWND parent_ = nullptr;
    HWND previousPageButton_ = nullptr;
    HWND nextPageButton_ = nullptr;
    HWND fromDateLabel_ = nullptr;
    HWND fromDatePicker_ = nullptr;
    HWND toDateLabel_ = nullptr;
    HWND toDatePicker_ = nullptr;
    HWND generateButton_ = nullptr;
    HWND backButton_ = nullptr;
    HWND chart20Button_ = nullptr;
    HWND chart60Button_ = nullptr;
    HWND aiVerificationToggleButton_ = nullptr;
    std::vector<HWND> detailsButtons_;
    std::vector<HWND> filterButtons_;
    std::vector<HWND> filterLists_;
    std::vector<bool> openFilterLists_;
    std::map<std::string, std::vector<TransactionReportFilterOption>>
        filterOptions_;
    std::map<std::string, std::vector<std::string>> appliedFilters_;
    std::string appliedStartDate_;
    std::string appliedEndDate_;
    bool filterOptionsLoaded_ = false;
    bool visible_ = false;
    bool detailsVisible_ = false;
    bool aiVerificationsVisible_ = false;
    bool hasNextPage_ = false;
    std::size_t currentPage_ = 0;
    std::size_t pageCount_ = 1;
    std::size_t chartWindowMinutes_ = 20;
    std::vector<SignalReportEntry> signals_;
    SignalReportSummary summary_;
    SignalPotentialDetails details_;
    std::string detailsSignalDatetime_;
    std::string detailsAlgorithmName_;
    std::string detailsSignalDirection_;
    std::string detailsProduct_;
    std::vector<HWND> aiReasonButtons_;
    std::vector<HWND> aiReasonTexts_;
    std::vector<bool> aiReasonExpanded_;
    std::vector<HWND> transactionLinkButtons_;
    std::vector<std::string> transactionLinkIds_;
    std::string detailsSignalId_;
    std::function<bool()> backHandler_;
    std::function<void(const std::string&)> openTransactionHandler_;
    std::string detailsStatus_;
    std::string status_;
    HFONT buttonFont_ = nullptr;
    int buttonFontHeight_ = 0;
    HFONT detailsButtonFont_ = nullptr;
    int detailsButtonFontHeight_ = 0;
    HFONT aiReasonButtonFont_ = nullptr;
    int aiReasonButtonFontHeight_ = 0;
    HFONT filterFont_ = nullptr;
    int filterFontHeight_ = 0;
};
