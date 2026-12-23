#pragma once
#define WIN32_LEAN_AND_MEAN
#include <windows.h>

#include <condition_variable>
#include <mutex>
#include <thread>
#include <vector>

#include "ApprovalHandler.h"
#include "LiveQuote.h"
#include "RealTradeProposal.h"
#include "RealTradeProposalDialog.h"
#include "RealTradeProposalQueue.h"

/**
 * Łączy wykrywanie nowych propozycji, powiadomienie i okno decyzji (Backend).
 * W tle co kilka sekund pyta lokalne API o nowe propozycje; w wątku interfejsu
 * zarządza kolejką i oknem, więc kolejna propozycja nigdy nie podmienia
 * treści okna, które użytkownik właśnie ocenia.
 */
class RealTradeProposalCoordinator {
public:
    ~RealTradeProposalCoordinator();

    /**
     * Uruchamia odpytywanie API i przygotowuje okno decyzji.
     * @param instance Instancja aplikacji Windows.
     * @param mainWindow Okno główne; otrzymuje komunikat o nowych propozycjach.
     * @param arrivedMessage Identyfikator komunikatu okna (WM_APP + n).
     * @param quoteProvider Źródło kwotowań bid/ask (może zwracać brak danych).
     * @param approvalHandler Wysyłka zatwierdzonej propozycji; pusta funkcja
     *        oznacza, że wysyłka zleceń jest niedostępna.
     * @param describeEnvironment Opis konta PAPER/LIVE pokazywany w oknie
     *        zgody (może być pusty).
     * @return false, jeśli nie udało się uruchomić wątku odpytywania.
     */
    bool start(
        HINSTANCE instance, HWND mainWindow, UINT arrivedMessage,
        QuoteProvider quoteProvider, ApprovalHandler approvalHandler,
        EnvironmentDescriber describeEnvironment = {});

    /**
     * Zatrzymuje odpytywanie i zamyka okno (wywołać przy zamykaniu aplikacji).
     */
    void stop();

    /**
     * Przenosi nowe propozycje do kolejki, pokazuje okno i gra dźwięk.
     * Wywoływane w wątku interfejsu po komunikacie z wątku odpytywania.
     */
    void onProposalsArrived();

private:
    /**
     * Pętla wątku tła: pobiera i oznacza propozycje jako pokazane (Backend).
     */
    void pollLoop();

    /**
     * Zapisuje odrzucenie i przechodzi do następnej propozycji (Backend).
     */
    void handleDecline(const RealTradeProposal& proposal);

    /**
     * Przechodzi do następnej propozycji z kolejki albo chowa okno.
     */
    void advance();

    HINSTANCE instance_ = nullptr;
    HWND mainWindow_ = nullptr;
    UINT arrivedMessage_ = 0;
    ApprovalHandler approvalHandler_;
    RealTradeProposalDialog dialog_;
    RealTradeProposalQueue queue_;

    std::thread worker_;
    std::mutex mutex_;
    std::condition_variable wakeUp_;
    bool stopRequested_ = false;
    // Propozycje przekazane z wątku tła, jeszcze nieodebrane przez interfejs.
    std::vector<RealTradeProposal> arrived_;
};
