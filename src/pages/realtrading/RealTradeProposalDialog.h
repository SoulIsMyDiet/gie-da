#pragma once
#define WIN32_LEAN_AND_MEAN
#include <windows.h>

#include <array>
#include <cstddef>
#include <functional>
#include <optional>
#include <string>

#include "ApprovalHandler.h"
#include "LiveQuote.h"
#include "RealTradeProposal.h"
#include "TradePriceCalculator.h"

/**
 * Okno z propozycją rzeczywistej transakcji (Front z elementami Backend).
 * Pokazuje dane sygnału oraz cenę bid/ask odświeżaną co ok. 5 sekund
 * i na jej podstawie przelicza TP/SL. Samo nie wysyła żadnych zleceń –
 * decyzje przekazuje przez wywołania zwrotne.
 */
class RealTradeProposalDialog {
public:
    /**
     * Wywołania zwrotne obsługujące decyzje użytkownika.
     */
    struct Callbacks {
        // „Zgoda”: dane są już zwalidowane (kwota, świeża cena, poziomy).
        // Pusta funkcja oznacza, że wysyłka zleceń jest niedostępna.
        ApprovalHandler approve;
        // „Anuluj” lub zamknięcie okna: żadne zlecenie nie jest wysyłane.
        std::function<void(const RealTradeProposal&)> decline;
        // Opis konta (PAPER/LIVE) pokazywany na górze okna; pusty = nieznane.
        EnvironmentDescriber describeEnvironment;
    };

    /**
     * Zapamiętuje zależności; okno powstaje przy pierwszym pokazaniu.
     * @param instance Instancja aplikacji Windows.
     * @param owner Okno główne aplikacji (właściciel okna propozycji).
     * @param quoteProvider Źródło kwotowań bid/ask; może zwracać pusty wynik.
     * @param callbacks Obsługa decyzji użytkownika.
     */
    void configure(
        HINSTANCE instance, HWND owner, QuoteProvider quoteProvider,
        Callbacks callbacks);

    /**
     * Pokazuje propozycję i blokuje na chwilę przyciski, aby przypadkowy
     * klik nie zatwierdził nowo wyświetlonego, innego sygnału.
     * @param proposal Propozycja do oceny.
     * @param waitingCount Liczba propozycji czekających w kolejce.
     * @return false, jeśli nie udało się utworzyć okna.
     */
    bool show(const RealTradeProposal& proposal, std::size_t waitingCount);

    /**
     * Aktualizuje licznik propozycji czekających w kolejce.
     */
    void setWaitingCount(std::size_t waitingCount);

    /**
     * Chowa okno i zatrzymuje odświeżanie cen.
     */
    void hide();

    /**
     * Niszczy okno (przy zamykaniu aplikacji).
     */
    void destroy();

private:
    // Kolejność pól tekstowych w oknie (Front).
    enum Field : std::size_t {
        Instrument, Direction, Algorithm, AiName, AiDecision, PromptVersion,
        SignalTime, SimEntry, SimTakeProfit, SimStopLoss, BidAsk,
        LastUpdate, DataStatus, ProposedEntry, ProposedTakeProfit,
        ProposedStopLoss, FieldCount
    };

    /**
     * Tworzy okno i kontrolki (Front).
     */
    bool createWindowIfNeeded();

    /**
     * Wypełnia stałe pola danymi propozycji (Front).
     */
    void fillSignalFields();

    /**
     * Pobiera kwotowanie z dostawcy i zapamiętuje je (Backend).
     */
    void refreshQuote();

    /**
     * Odświeża pola rynku, wiek danych i poziomy TP/SL (mix).
     */
    void refreshMarketDisplay();

    /**
     * Odświeża baner z rodzajem konta PAPER/LIVE (Front).
     */
    void refreshEnvironmentBanner();

    /**
     * Obsługuje „Zgoda”: waliduje i przekazuje propozycję dalej (mix).
     */
    void onApprove();

    /**
     * Obsługuje „Anuluj” i zamknięcie okna (Backend).
     */
    void onDecline();

    /**
     * Ustawia komunikat pod danymi; problem jest zaznaczany kolorem (Front).
     */
    void setMessage(const std::string& message, bool isProblem);

    /**
     * Włącza lub wyłącza przyciski zależnie od stanu (Front).
     */
    void updateButtons();

    /**
     * Obsługuje komunikaty okna.
     */
    static LRESULT CALLBACK windowProcedure(
        HWND window, UINT message, WPARAM wParam, LPARAM lParam);

    HINSTANCE instance_ = nullptr;
    HWND owner_ = nullptr;
    HWND window_ = nullptr;
    std::array<HWND, FieldCount> fields_{};
    HWND amountEdit_ = nullptr;
    HWND messageLabel_ = nullptr;
    HWND queueLabel_ = nullptr;
    HWND environmentLabel_ = nullptr;
    bool environmentIsLive_ = false;
    HWND approveButton_ = nullptr;
    HWND declineButton_ = nullptr;
    QuoteProvider quoteProvider_;
    Callbacks callbacks_;
    std::optional<RealTradeProposal> proposal_;
    LiveQuote quote_;
    QuoteStatus quoteStatus_ = QuoteStatus::Unavailable;
    std::optional<MarketLevels> levels_;
    std::string levelsError_;
    std::size_t waitingCount_ = 0;
    bool messageIsProblem_ = false;
    // Zabezpieczenie przed ponownym wejściem podczas obsługi „Zgoda”.
    bool busy_ = false;
    ULONGLONG buttonsEnabledAtMs_ = 0;
    ULONGLONG lastQuoteReadAtMs_ = 0;
};
