#pragma once

#define WIN32_LEAN_AND_MEAN
#include <windows.h>

#include <cstddef>
#include <map>
#include <optional>
#include <string>
#include <vector>

#include "CandleHistoryClient.h"

/**
 * Zarządza filtrami i dynamiczną tabelą raportu transakcji.
 */
class TransactionsPage {
public:
    ~TransactionsPage();

    /**
     * Tworzy filtry daty, przyciski kolumn, listy wyboru i nawigację.
     * @param instance Instancja aplikacji Windows.
     * @param parent Okno nadrzędne dla utworzonych kontrolek.
     * @return true, jeśli wszystkie kontrolki utworzono poprawnie.
     * @throws std::bad_alloc Gdy nie można przydzielić pamięci na stan filtrów.
     */
    bool create(HINSTANCE instance, HWND parent);

    /**
     * Otwiera widok i pokazuje listy opcji dla zaznaczonych kolumn.
     * @return Brak (funkcja zmienia widoczność kontrolek).
     * @throws std::bad_alloc Gdy nie można wczytać lub wyświetlić opcji filtrów.
     */
    void open();

    /**
     * Ukrywa widok i zamyka wszystkie otwarte listy filtrów.
     * @return Brak (funkcja zmienia widoczność kontrolek).
     */
    void close();

    /**
     * Sprawdza, czy widok transakcji jest aktualnie otwarty.
     * @return true, jeśli widok jest widoczny.
     */
    bool isVisible() const;

    /**
     * Obsługuje generowanie raportu i zmianę strony tabeli.
     * @param controlId Identyfikator klikniętej kontrolki.
     * @param notificationCode Kod powiadomienia Windows.
     * @return true, jeśli komunikat należał do tego widoku.
     * @throws std::bad_alloc Gdy aktualizacja listy wymaga pamięci, której brakuje.
     */
    bool handleCommand(int controlId, int notificationCode);

    /**
     * Sprawdza kliknięcie w prawidłowe ID sygnału z bieżącej strony.
     * @param point Pozycja kliknięcia względem okna aplikacji.
     * @param signalId Otrzymuje kliknięty identyfikator.
     * @return true, jeśli kliknięto aktywny link do sygnału.
     */
    bool handleSignalIdClick(POINT point, std::string& signalId) const;

    /**
     * Sprawdza kliknięcie w prawidłowe ID transakcji z bieżącej strony.
     * @param point Pozycja kliknięcia względem okna aplikacji.
     * @param transactionId Otrzymuje kliknięty identyfikator transakcji.
     * @return true, jeśli kliknięto aktywny link do transakcji.
     */
    bool handleTransactionIdClick(
        POINT point, std::string& transactionId) const;

    /**
     * Ustawia kursor dłoni, gdy znajduje się nad linkiem ID sygnału
     * lub transakcji.
     * @return true, jeśli kursor został zmieniony.
     */
    bool handleSignalIdSetCursor() const;

    /**
     * Dopasowuje układ i czcionki kontrolek do rozmiaru okna.
     * @return Brak (funkcja zmienia położenie kontrolek).
     */
    void positionControls();

    /**
     * Rysuje wybrane kolumny, rekordy i wiersz podsumowania.
     * @param deviceContext Kontekst używany do rysowania.
     * @param clientArea Obszar dostępny dla widoku.
     * @return Brak (funkcja rysuje zawartość widoku).
     * @throws std::bad_alloc Gdy nie można utworzyć tekstu wyświetlanego w tabeli.
     */
    void draw(HDC deviceContext, RECT& clientArea) const;

private:
    /**
     * Pobiera wybraną stronę raportu z aktywnym zestawem kolumn i filtrów.
     * @return Brak (wynik zapisuje w stanie widoku).
     * @throws std::bad_alloc Gdy nie można przydzielić pamięci na wynik.
     */
    void loadCurrentPage();

    /**
     * Odczytuje formularz i generuje pierwszą stronę nowego raportu.
     * @param closeFilterLists true, aby zamknąć listy po ręcznym generowaniu;
     * false zachowuje je podczas automatycznej aktualizacji tabeli.
     * @return Brak (wynik zapisuje w stanie widoku).
     * @throws std::bad_alloc Gdy nie można przydzielić pamięci na filtry.
     */
    void generateReport(bool closeFilterLists = true);

    /**
     * Otwiera okno generatora raportów PDF i CSV dla bieżących filtrów.
     * @return Brak (wyniki są zapisywane do plików wybranych przez użytkownika).
     * @throws std::bad_alloc Gdy nie można przydzielić pamięci na filtry.
     */
    void openReportGenerator();

    /**
     * Pobiera aktualne opcje i pokazuje listę dla wskazanego filtra.
     * @param filterIndex Indeks pola w konfiguracji przycisków raportu.
     * @return true, jeśli pobrano i pokazano listę opcji.
     * @throws std::bad_alloc Gdy nie można przydzielić pamięci na opcje.
     */
    bool showFilterOptions(std::size_t filterIndex);

    /**
     * Zwraca algorytmy zgodne z podanymi instrumentami lub pełną listę.
     * @param products Instrumenty wybrane w filtrze Instrument.
     * @param restrictToProducts true, aby ograniczyć wynik do tych instrumentów.
     * @return Opcje algorytmów zachowujące oryginalne wartości i etykiety.
     */
    std::vector<TransactionReportFilterOption> algorithmOptionsForProducts(
        const std::vector<std::string>& products,
        bool restrictToProducts) const;

    /**
     * Usuwa niepasujące algorytmy z wyboru i odświeża otwartą listę.
     * @return true, jeśli otwarta lista została poprawnie zaktualizowana.
     */
    bool refreshAlgorithmOptionsForSelectedProducts();

    /**
     * Zwraca indeksy kolumn, które mają być widoczne w tabeli.
     * @return Indeksy źródłowych kolumn raportu po ukryciu instrumentu.
     */
    std::vector<std::size_t> visibleColumnIndexes() const;

    /**
     * Sprawdza, czy aktywne wybory konkretnych instrumentów i algorytmów
     * pozwalają ukryć kolumnę Instrument w tabeli.
     * @return true, jeśli kolumna Instrument jest zbędna dla bieżącego widoku.
     */
    bool shouldHideInstrumentColumn() const;

    /**
     * Zapisuje zaznaczone wartości wskazanej listy po każdej zmianie.
     * @param filterIndex Indeks filtra, którego lista zmieniła zaznaczenie.
     * @return Brak (funkcja uaktualnia stan filtrów).
     * @throws std::bad_alloc Gdy nie można przydzielić pamięci na wartości filtra.
     */
    void storeFilterSelection(std::size_t filterIndex);

    /**
     * Zwraca klucze wybranych kolumn w kolejności widocznej w formularzu.
     * @return Lista kluczy aktywnych kolumn.
     * @throws std::bad_alloc Gdy nie można przydzielić pamięci na listę.
     */
    std::vector<std::string> selectedColumnKeys() const;

    /**
     * Zwraca wybrane wartości filtrów aktywnych kolumn.
     * @return Mapa kluczy kolumn na wybrane wartości.
     * @throws std::bad_alloc Gdy nie można przydzielić pamięci na mapę.
     */
    std::map<std::string, std::vector<std::string>> selectedFilterValues() const;

    /**
     * Pokazuje lub ukrywa kontrolki i ustawia ich aktywność.
     * @return Brak (funkcja aktualizuje właściwości kontrolek).
     */
    void updateControls();

    /**
     * Znajduje link ID (sygnału lub transakcji) pod wskazanym punktem okna.
     * @param point Pozycja względem okna aplikacji.
     * @param columnKey Klucz kolumny z ID: "signal_id" albo "transaction_id".
     * @param signalId Otrzymuje identyfikator, jeśli punkt wskazuje link.
     * @return true, jeśli punkt znajduje się nad prawidłowym linkiem.
     */
    bool findIdLink(
        POINT point, const std::string& columnKey,
        std::string& signalId) const;

    HWND parent_ = nullptr;
    HINSTANCE instance_ = nullptr;
    HWND reportGeneratorButton_ = nullptr;
    HWND fromDateLabel_ = nullptr;
    HWND fromDatePicker_ = nullptr;
    HWND toDateLabel_ = nullptr;
    HWND toDatePicker_ = nullptr;
    HWND fromTimeLabel_ = nullptr;
    HWND fromTimeSelector_ = nullptr;
    HWND fromTimeIncreaseButton_ = nullptr;
    HWND fromTimeDecreaseButton_ = nullptr;
    HWND toTimeLabel_ = nullptr;
    HWND toTimeSelector_ = nullptr;
    HWND toTimeIncreaseButton_ = nullptr;
    HWND toTimeDecreaseButton_ = nullptr;
    HWND generateButton_ = nullptr;
    HWND latestTransactionsButton_ = nullptr;
    HWND previousPageButton_ = nullptr;
    HWND nextPageButton_ = nullptr;
    HWND selectedCandleMinuteInput_ = nullptr;
    HWND selectedCandleMinuteConfirmButton_ = nullptr;
    // Front: selektor wariantu TP/SL nad tabelą (lewa strona wiersza stronicowania).
    HWND variantLabel_ = nullptr;
    HWND variantSelector_ = nullptr;
    // Backend: klucz wariantu TP/SL przekazywany do API (domyślnie oryginał).
    std::string selectedVariant_ = "original";
    std::vector<HWND> filterButtons_;
    std::vector<HWND> filterLists_;
    std::vector<bool> openFilterLists_;
    std::vector<bool> filterSelected_;
    std::vector<std::vector<std::string>> filterOptionValues_;
    std::vector<std::vector<std::string>> selectedFilterValues_;
    mutable std::vector<std::wstring> spreadTooltipTexts_;
    std::map<std::string, std::vector<TransactionReportFilterOption>>
        filterOptions_;
    HWND spreadTooltip_ = nullptr;
    bool filterOptionsLoaded_ = false;
    bool visible_ = false;
    bool generated_ = false;
    bool hasNextPage_ = false;
    bool selectedCandleMinuteInputVisible_ = false;
    // Czy pokazywać też transakcje bez wyliczonej wartości sygnału (20 min).
    bool showLatestTransactions_ = false;
    std::size_t currentPage_ = 0;
    std::string appliedStartDate_;
    std::string appliedEndDate_;
    std::string appliedStartTime_;
    std::string appliedEndTime_;
    std::vector<std::string> appliedColumns_;
    std::map<std::string, std::vector<std::string>> appliedFilters_;
    TransactionReportPage report_;
    std::optional<int> selectedCandleMinute_;
    std::string status_;
    HFONT controlFont_ = nullptr;
    int controlFontHeight_ = 0;
    HFONT buttonFont_ = nullptr;
    int buttonFontHeight_ = 0;
    HFONT filterButtonFont_ = nullptr;
    int filterButtonFontHeight_ = 0;
    HFONT variantFont_ = nullptr;
    int variantFontHeight_ = 0;
};
