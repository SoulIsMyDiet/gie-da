#pragma once

#define WIN32_LEAN_AND_MEAN
#include <windows.h>

#include <array>
#include <string>
#include <vector>

#include "CandleHistoryClient.h"

/**
 * Zwraca kolor dodatniej, ujemnej albo zerowej różnicy.
 * @param comparison Znak liczbowej różnicy IBKR minus drugie źródło.
 * @return Zielony, czerwony albo neutralny kolor tekstu.
 */
inline COLORREF candleComparisonColorForSign(int comparison) noexcept {
    return comparison < 0
        ? RGB(200, 0, 0)
        : comparison > 0
            ? RGB(0, 128, 0)
            : RGB(80, 80, 80);
}

inline constexpr std::array<int, 7> candleComparisonColumnWidthWeights{{
    340, 110, 110, 110, 110, 110, 110
}};

/**
 * Wyświetla różnice świec IBKR względem źródła wybranego z katalogu API.
 */
class CandleComparisonPage {
public:
    ~CandleComparisonPage();

    /**
     * Tworzy filtry źródła, instrumentu i przyciski paginacji.
     * @param instance Instancja aplikacji Windows.
     * @param parent Okno, w którym zostaną utworzone przyciski.
     * @return true, jeśli wszystkie kontrolki utworzono poprawnie.
     */
    bool create(HINSTANCE instance, HWND parent);

    /**
     * Otwiera widok, ładuje dostępne źródła i pobiera pierwszą stronę.
     */
    void open();

    /**
     * Zamyka widok i ukrywa kontrolki paginacji.
     */
    void close();

    /**
     * Informuje, czy zestawienie jest aktualnie widoczne.
     */
    bool isVisible() const;

    /**
     * Obsługuje filtry źródła, instrumentu i przyciski paginacji.
     * @param controlId Identyfikator klikniętej kontrolki.
     * @param notificationCode Kod powiadomienia Windows.
     * @return true, jeśli komunikat należał do tego widoku.
     */
    bool handleCommand(int controlId, int notificationCode);

    /**
     * Ustawia przyciski paginacji odpowiednio do rozmiaru okna.
     */
    void positionControls();

    /**
     * Rysuje tabelę różnic IBKR minus wybrane źródło.
     */
    void draw(HDC deviceContext, RECT& clientArea) const;

private:
    /**
     * Pobiera katalog źródeł i wypełnia nim listę wyboru.
     * @return true, jeśli API zwróciło co najmniej jedno źródło.
     */
    bool loadSources();

    /**
     * Pobiera instrumenty dostępne dla źródła i odświeża ich selektor.
     * @param preserveSelection Czy zachować poprzedni wybór, jeśli nadal istnieje.
     * @return true, jeśli API zwróciło poprawną listę.
     */
    bool loadInstruments(bool preserveSelection);

    /**
     * Pobiera stronę dla wybranego źródła i sprawdza każdą różnicę.
     */
    void loadCurrentPage();

    /**
     * Pokazuje lub ukrywa przyciski zgodnie ze stanem paginacji.
     */
    void updateControls();

    HWND parent_ = nullptr;
    HWND sourceLabel_ = nullptr;
    HWND sourceSelector_ = nullptr;
    HWND instrumentLabel_ = nullptr;
    HWND instrumentSelector_ = nullptr;
    HWND previousPageButton_ = nullptr;
    HWND nextPageButton_ = nullptr;
    bool visible_ = false;
    bool sourcesLoaded_ = false;
    bool hasNextPage_ = false;
    std::size_t currentPage_ = 0;
    std::size_t selectedSourceIndex_ = 0;
    std::string selectedInstrument_;
    std::vector<CandleComparisonSource> sources_;
    std::vector<std::string> instruments_;
    std::vector<CandleComparisonEntry> candles_;
    std::string status_;
    HFONT controlFont_ = nullptr;
    int controlFontHeight_ = 0;
};
