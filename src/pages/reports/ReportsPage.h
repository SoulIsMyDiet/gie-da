#pragma once

#define WIN32_LEAN_AND_MEAN
#include <windows.h>

#include <string>
#include <vector>

#include "CandleHistoryClient.h"

/**
 * Określa źródło danych wyświetlanych w tabeli świec.
 */
enum class CandleReportSource {
    TwelveData,
    Ibkr,
    CTrader,
};

class ReportsPage {
public:
    /**
     * Ustawia tabelę zwykłych świec, IBKR albo cTrader.
     * @param source Źródło danych używane przy otwieraniu kolejnych stron.
     */
    explicit ReportsPage(
        CandleReportSource source = CandleReportSource::TwelveData);

    ~ReportsPage();

    /**
     * Tworzy filtry cTrader i przyciski paginacji strony raportów.
     * @param instance Instancja aplikacji Windows.
     * @param parent Okno, w którym zostaną utworzone przyciski.
     * @return true, jeśli oba przyciski utworzono poprawnie.
     */
    bool create(HINSTANCE instance, HWND parent);

    /**
     * Otwiera stronę i pobiera pierwszą, najnowszą stronę świec.
     */
    void open();

    /**
     * Zamyka stronę i ukrywa kontrolki paginacji.
     */
    void close();

    /**
     * Informuje, czy strona raportów jest aktualnie widoczna.
     */
    bool isVisible() const;

    /**
     * Obsługuje zmianę filtrów i kliknięcia przycisków paginacji.
     * @param controlId Identyfikator klikniętej kontrolki.
     * @param notificationCode Kod powiadomienia Windows.
     * @return true, jeśli komunikat należał do tej strony.
     */
    bool handleCommand(int controlId, int notificationCode);

    /**
     * Ustawia filtry i przyciski, dostosowując ich pozycję do rozmiaru okna.
     */
    void positionControls();

    /**
     * Rysuje tabelę świec, komunikat stanu i numer aktualnej strony.
     */
    void draw(HDC deviceContext, RECT& clientArea) const;

private:
    /**
     * Pobiera dane aktualnej strony i aktualizuje stan widoku.
     */
    void loadCurrentPage();

    /**
     * Pobiera instrumenty i interwały cTrader oraz odświeża ich selektory.
     * @return true, jeśli API zwróciło poprawne opcje filtrów.
     */
    bool loadCTraderFilters();

    /**
     * Pokazuje lub ukrywa filtry i paginację zgodnie ze stanem strony.
     */
    void updateControls();

    HWND parent_ = nullptr;
    HWND instrumentLabel_ = nullptr;
    HWND instrumentSelector_ = nullptr;
    HWND timeframeLabel_ = nullptr;
    HWND timeframeSelector_ = nullptr;
    HWND previousPageButton_ = nullptr;
    HWND nextPageButton_ = nullptr;
    bool visible_ = false;
    bool hasNextPage_ = false;
    CandleReportSource source_;
    std::size_t currentPage_ = 0;
    std::string selectedInstrument_;
    std::string selectedTimeframe_;
    std::vector<std::string> instruments_;
    std::vector<std::string> timeframes_;
    std::vector<CandleReportEntry> candles_;
    std::string status_;
    HFONT buttonFont_ = nullptr;
    int buttonFontHeight_ = 0;
};
