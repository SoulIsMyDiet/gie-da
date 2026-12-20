#pragma once

#define WIN32_LEAN_AND_MEAN
#include <windows.h>

#include <functional>
#include <set>
#include <string>
#include <vector>

#include "CandleHistoryClient.h"
#include "TransactionDetailsModel.h"

/**
 * Obszar okna reagujący na kliknięcie (link albo nagłówek rozwijany).
 * Współrzędne są zapisywane podczas rysowania, względem okna aplikacji.
 */
struct TransactionDetailsHitRegion {
    RECT bounds{};
    std::string action;
    std::string payload;
};

/**
 * Mix: widok szczegółów pojedynczej transakcji (karta analityczna).
 *
 * Wykres otwiera osobne okno modalne (przycisk obok Powrotu).
 * Sekcje: nagłówek, parametry TP/SL, sygnał źródłowy, weryfikacja AI,
 * potencjał sygnału, warianty TP/SL oraz dane techniczne (domyślnie zwinięte).
 * Dane pobiera jednym żądaniem API, a nawigację (Powrót, przejście do
 * sygnału lub innej transakcji) deleguje do funkcji ustawionych przez
 * MainWindow, dzięki czemu strona nie zna reguł routingu.
 */
class TransactionDetailsPage {
public:
    ~TransactionDetailsPage();

    /**
     * Tworzy przycisk Powrót.
     * @param instance Instancja aplikacji Windows.
     * @param parent Okno nadrzędne.
     * @return true, gdy przycisk został utworzony.
     */
    bool create(HINSTANCE instance, HWND parent);

    /**
     * Pobiera dane transakcji i pokazuje widok.
     * Błąd pobrania (np. nieistniejące ID) jest pokazywany w widoku
     * i zapisywany w logu; funkcja nie rzuca wyjątków.
     * @param transactionId Dodatni identyfikator transakcji (tekst).
     */
    void openTransaction(const std::string& transactionId);

    /** Ukrywa widok i zwalnia pobrane dane. */
    void close();

    /** @return true, gdy widok jest widoczny. */
    bool isVisible() const;

    /** @return ID wyświetlanej transakcji albo pusty tekst. */
    std::string currentTransactionId() const;

    /**
     * Obsługuje kliknięcie przycisku Powrót.
     * @param controlId Identyfikator kontrolki.
     * @param notificationCode Kod powiadomienia Windows.
     * @return true, jeśli komunikat należał do tego widoku.
     */
    bool handleCommand(int controlId, int notificationCode);

    /**
     * Obsługuje kliknięcie linków i nagłówków rozwijanych sekcji.
     * @param point Pozycja kliknięcia względem okna aplikacji.
     * @return true, jeśli kliknięcie zostało obsłużone.
     */
    bool handleClick(POINT point);

    /**
     * Ustawia kursor dłoni nad klikalnymi elementami.
     * @return true, jeśli kursor został zmieniony.
     */
    bool handleSetCursor() const;

    /**
     * Przewija zawartość kółkiem myszy.
     * @param wheelDelta Wartość z komunikatu WM_MOUSEWHEEL.
     * @return true, jeśli widok jest widoczny i obsłużył przewijanie.
     */
    bool handleMouseWheel(int wheelDelta);

    /** Rozmieszcza przycisk Powrót. */
    void positionControls();

    /**
     * Rysuje całą kartę transakcji.
     * @param deviceContext Kontekst graficzny okna.
     * @param clientArea Obszar klienta okna.
     */
    void draw(HDC deviceContext, RECT& clientArea) const;

    /**
     * Ustawia obsługę Powrotu.
     * @param handler Zwraca true, gdy powrót został obsłużony.
     */
    void setBackHandler(std::function<bool()> handler);

    /**
     * Ustawia obsługę przejścia do szczegółów sygnału.
     * @param handler Otrzymuje ID sygnału.
     */
    void setOpenSignalHandler(
        std::function<void(const std::string&)> handler);

    /**
     * Ustawia obsługę przejścia do innej transakcji tego samego sygnału.
     * @param handler Otrzymuje ID transakcji.
     */
    void setOpenTransactionHandler(
        std::function<void(const std::string&)> handler);

private:
    /** @return Obszar przewijanej zawartości (bez wiersza przycisku). */
    RECT viewportArea(const RECT& clientArea) const;

    /** Ogranicza przewinięcie do zakresu zawartości. */
    void clampScroll() const;

    HINSTANCE instance_ = nullptr;
    HWND parent_ = nullptr;
    HWND backButton_ = nullptr;
    HWND chartButton_ = nullptr;
    HFONT buttonFont_ = nullptr;
    int buttonFontHeight_ = 0;
    bool visible_ = false;
    std::string transactionId_;
    std::string status_;
    TransactionDetails details_;
    bool loaded_ = false;
    std::set<std::string> expanded_;
    mutable int scrollOffset_ = 0;
    mutable int contentHeight_ = 0;
    mutable int viewportHeight_ = 0;
    mutable std::vector<TransactionDetailsHitRegion> hitRegions_;
    std::function<bool()> backHandler_;
    std::function<void(const std::string&)> openSignalHandler_;
    std::function<void(const std::string&)> openTransactionHandler_;
};
