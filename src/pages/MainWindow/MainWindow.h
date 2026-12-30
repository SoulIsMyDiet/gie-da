#pragma once

#define WIN32_LEAN_AND_MEAN
#include <windows.h>

#include <mutex>
#include <string>
#include <thread>

#include "DailySentencePicker.h"
#include "CandleGapsPage.h"
#include "CandleComparisonPage.h"
#include "ReportsPage.h"
#include "SignalsPage.h"
#include "TransactionsPage.h"
#include "TransactionDetailsPage.h"
#include "NavigationHistory.h"
#include "PromptRegistryPage.h"
#include "RealTradingPage.h"
#include "ComparisonPage.h"
#include "RealTradeProposalCoordinator.h"
#include "StockPriceMonitor.h"
#include "TodoManager.hpp"
#include "TodoScheduler.hpp"
#include "TodoView.hpp"
#include "ViewRegistry.hpp"

#ifdef ENABLE_IBKR_TWS_API
#include "IBGatewayClient.h"
#include "IBKRTradingEngine.h"
#include "HttpOrderStore.h"
#include "OrderEventRecorder.h"
#include "RealTradeApprovalService.h"

#include <memory>
#include <vector>
#endif

class MainWindow {
public:
    /**
     * Łączy widok To-do i harmonogram ze wspólnym managerem oraz rejestrem.
     */
    MainWindow();

    /**
     * Zwalnia czcionkę używaną przez przyciski głównego okna.
     */
    ~MainWindow();

    /**
     * Rejestruje i tworzy główne okno, a następnie je wyświetla.
     */
    bool create(HINSTANCE instance, int showCommand);

    /**
     * Obsługuje komunikaty Windows aż do zamknięcia aplikacji.
     */
    int run();

private:
    /**
     * Przekazuje komunikaty do obiektu MainWindow przypisanego do okna.
     */
    static LRESULT CALLBACK windowProcedure(
        HWND window, UINT message, WPARAM wParam, LPARAM lParam);

    /**
     * Obsługuje komunikat po odnalezieniu obiektu przez procedurę okna.
     */
    LRESULT handleMessage(UINT message, WPARAM wParam, LPARAM lParam);

    /**
     * Tworzy widoki i uruchamia istniejące oraz nowe zadania w tle.
     * @return true, jeśli wszystkie usługi wystartowały; w przeciwnym razie false.
     */
    bool onCreate();

    /**
     * Rejestruje dotychczasowe widoki i tworzy menu aplikacji.
     * @return true, jeśli menu i jego pozycje zostały utworzone poprawnie.
     */
    bool createMainMenu();

    /**
     * Przełącza aplikację na wybrany widok lub wraca do strony głównej.
     */
    void onNavigationClicked(int commandId);

    /**
     * Zamyka wszystkie strony przed otwarciem kolejnej.
     */
    void closeAllViews();

    /**
     * Podłącza obsługę nawigacji (Powrót, linki) do stron szczegółów.
     */
    void connectNavigationHandlers();

    /**
     * Ustala aktualne miejsce w aplikacji do zapamiętania przed przejściem.
     * @param location Otrzymuje widok (lub pozostaje bez zmian).
     * @return false, gdy aktualny widok nie należy do ścieżki Powrotu.
     */
    bool currentLocation(ViewLocation& location) const;

    /**
     * Zapamiętuje bieżący widok i otwiera szczegóły sygnału.
     * @param signalId ID sygnału.
     */
    void openSignalDetails(const std::string& signalId);

    /**
     * Zapamiętuje bieżący widok i otwiera szczegóły transakcji.
     * @param transactionId ID transakcji.
     */
    void openTransactionDetails(const std::string& transactionId);

    /**
     * Wraca do poprzedniego widoku z historii.
     * @return false, gdy historia jest pusta lub widoku nie da się odtworzyć.
     */
    bool navigateBack();

    /**
     * Otwiera stronę przypisaną do identyfikatora rejestru.
     */
    bool openView(int commandId);

    /**
     * Zwraca identyfikator aktualnie otwartego widoku lub zero.
     */
    int currentViewId() const;

    /**
     * Pobiera sentencję w osobnym wątku, aby nie blokować okna aplikacji.
     * @throws std::system_error, jeśli system nie może utworzyć nowego wątku.
     */
    void startDailySentenceRequest();

    /**
     * Rysuje stronę główną lub raporty na podstawie bieżącego stanu aplikacji.
     */
    void onPaint();

    /**
     * Zatrzymuje zadania w tle i kończy pętlę komunikatów Windows.
     */
    void onDestroy();

#ifdef ENABLE_IBKR_TWS_API
    /**
     * Rozpoczyna połączenie z wybranym portem standardowym Gateway.
     * @param port Port środowiska Paper albo Live.
     */
    void connectToIbkr(int port);

    /**
     * Aktualizuje tytuł okna i dostępność poleceń menu na podstawie statusu.
     */
    void updateIbkrStatus();

    /**
     * Włącza lub wyłącza polecenia menu zgodnie z bieżącym stanem połączenia.
     */
    void updateIbkrMenu();

    /**
     * Pokazuje komunikaty o statusach i realizacjach zleceń (Front).
     * Wywoływane wyłącznie w wątku UI.
     */
    void showOrderNotices();
#endif

    HINSTANCE instance_ = nullptr;
    HWND handle_ = nullptr;
    int showCommand_ = SW_SHOW;
    HMENU mainMenu_ = nullptr;
    std::mutex dailySentenceMutex_;
    std::string dailySentence_ = "Pobieranie sentencji dnia...";
    std::thread dailySentenceThread_;
    DailySentencePicker dailySentencePicker_;
    StockPriceMonitor candleMonitor_;
    TodoManager todoManager_;
    ViewRegistry viewRegistry_;
    TodoView todoView_;
    TodoScheduler todoScheduler_;
    ReportsPage reportsPage_;
    ReportsPage ibkrCandlesPage_{CandleReportSource::Ibkr};
    ReportsPage ctraderCandlesPage_{CandleReportSource::CTrader};
    CandleComparisonPage candleComparisonPage_;
    CandleGapsPage candleGapsPage_;
    SignalsPage signalsPage_;
    TransactionsPage transactionsPage_;
    TransactionDetailsPage transactionDetailsPage_;
    NavigationHistory navigationHistory_;
    PromptRegistryPage algorithmPromptRegistryPage_{
        "algorithm", L"Prompty algorytmów"};
    PromptRegistryPage verificationPromptRegistryPage_{
        "verification", L"Prompty weryfikacji AI"};
    RealTradingPage realTradingPage_;
    ComparisonPage liveComparisonPage_;
    // Backend: wykrywanie propozycji rzeczywistych transakcji i okno decyzji.
    RealTradeProposalCoordinator proposalCoordinator_;
#ifdef ENABLE_IBKR_TWS_API
    std::string lastIbkrErrorShown_;
    // Kolejność ma znaczenie: odbiorca zdarzeń i magazyn muszą przeżyć klienta
    // IBKR, a serwis zatwierdzania (używa klienta) musi zniknąć przed nim.
    std::mutex orderNoticeMutex_;
    std::vector<std::string> orderNotices_;
    OrderEventRecorder orderRecorder_;
    HttpOrderStore orderStore_;
    IBGatewayClient ibkrClient_;
    std::unique_ptr<RealTradeApprovalService> approvalService_;
#endif
};
