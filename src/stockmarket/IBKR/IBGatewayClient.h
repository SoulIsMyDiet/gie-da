#pragma once

#include "CandleHistoryClient.h"
#include "DefaultEWrapper.h"
#include "EReaderOSSignal.h"
#include "LiveQuote.h"
#include "OrderEvents.h"

#include <memory>
#include <array>
#include <atomic>
#include <chrono>
#include <cstddef>
#include <cstdint>
#include <condition_variable>
#include <deque>
#include <functional>
#include <mutex>
#include <string>
#include <thread>
#include <unordered_map>
#include <unordered_set>
#include <vector>

enum class IBGatewayConnectionState {
    Disconnected,
    Connecting,
    Connected,
    Disconnecting,
    Error
};

/**
 * Przechowuje stan połączenia i krótki komunikat do wyświetlenia użytkownikowi.
 */
struct IBGatewayConnectionStatus {
    IBGatewayConnectionState state = IBGatewayConnectionState::Disconnected;
    std::string message = "Rozłączono.";
};

/**
 * Przechowuje ostatnią świecę EUR/USD, także tę aktualnie tworzoną.
 */
struct IBGatewayOneMinuteCandle {
    bool available = false;
    std::int64_t timestampUtc = 0;
    std::string timestamp;
    double open = 0.0;
    double high = 0.0;
    double low = 0.0;
    double close = 0.0;
    std::string message =
        "Połącz z IB Gateway, aby pobrać świecę EUR/USD 1-minutową.";
};

/**
 * Przechowuje ostatnie dostępne ceny bid i ask dla instrumentu IBKR.
 */
struct IBGatewayQuoteSnapshot {
    bool bidAvailable = false;
    bool askAvailable = false;
    bool delayed = false;
    double bid = 0.0;
    double ask = 0.0;
    // Chwile (UTC ms) ostatnich ticków; 0 oznacza brak danych.
    std::int64_t bidReceivedAtUtcMs = 0;
    std::int64_t askReceivedAtUtcMs = 0;
    std::string message = "Oczekiwanie na kwotowania bid/ask z IBKR.";
};

/**
 * Zarządza połączeniem socketowym z IB Gateway w osobnym wątku.
 */
class IBKRTradingEngine;

class IBGatewayClient final : public DefaultEWrapper {
public:
    using StatusChangedCallback = std::function<void()>;
    using SignalSavedCallback = std::function<bool(std::size_t)>;

    /**
     * Zatrzymuje wątek klienta i zwalnia zasoby sygnału czytelnika.
     */
    ~IBGatewayClient();

    /**
     * Rozpoczyna asynchroniczne połączenie z IB Gateway.
     * @param host Adres serwera, na przykład 127.0.0.1.
     * @param port Port API Gateway.
     * @param clientId Identyfikator sesji klienta API; musi być nieujemny.
     * @param error Opis przyczyny, jeśli połączenie nie mogło wystartować.
     * @return true, jeśli rozpoczęto próbę połączenia.
     * @throws std::system_error, jeśli nie można dołączyć zakończonego wątku.
     */
    bool connect(
        const std::string& host,
        int port,
        int clientId,
        std::string& error);

    /**
     * Zatrzymuje połączenie i czeka na zakończenie wątku klienta.
     * @throws std::system_error, jeśli system nie może połączyć wątków.
     */
    void disconnect();

    /**
     * Zleca pobranie i zapis ostatnich 1000 zamkniętych świec dla rejestru IBKR.
     * @param error Otrzymuje opis błędu, jeśli synchronizacja nie mogła ruszyć.
     * @return true, jeśli zadanie zostało przyjęte.
     * @throws std::bad_alloc, jeśli nie można przygotować komunikatu statusu.
     */
    bool requestHistorySync(std::string& error);

    /**
     * Sprawdza, czy trwa pobieranie lub zapis historii IBKR.
     * @return true, gdy synchronizacja blokuje ponowne uruchomienie.
     */
    bool historySyncInProgress() const;

    /**
     * Zwraca bezpieczną dla wielu wątków kopię bieżącego statusu.
     * @return Aktualny stan połączenia i komunikat dla użytkownika.
     */
    IBGatewayConnectionStatus status() const;

    /**
     * Zwraca kopię ostatniej świecy i jej statusu.
     * @return Dane ostatniej świecy 1-minutowej albo opis oczekiwania/błędu.
     */
    IBGatewayOneMinuteCandle candleSnapshot() const;

    /**
     * Zwraca kopię ostatnich kwotowań bid/ask.
     * @return Dostępne ceny lub komunikat o ich braku.
     */
    IBGatewayQuoteSnapshot quoteSnapshot() const;

    /**
     * Ustawia funkcję wywoływaną po każdej zmianie statusu.
     * @param callback Funkcja powiadamiająca, może być pusta.
     */
    void setStatusChangedCallback(StatusChangedCallback callback);

    /**
     * Ustawia funkcję odtwarzającą dźwięk dla nowych sygnałów z API.
     * @param callback Funkcja otrzymująca liczbę zapisanych sygnałów.
     */
    void setSignalSavedCallback(SignalSavedCallback callback);

    /**
     * Włącza obsługę zleceń na istniejącym połączeniu (Backend).
     * Należy wywołać przed connect(); kolejne wywołania zwracają ten sam silnik.
     * @param sink Odbiorca zdarzeń zleceń; musi żyć dłużej niż klient.
     * @return Silnik zleceń implementujący OrderGateway.
     * @throws std::bad_alloc, jeśli nie można utworzyć silnika.
     */
    IBKRTradingEngine& enableTrading(OrderEventSink& sink);

    /**
     * Zwraca bieżące kwotowanie bid/ask produktu z oceną świeżości (Backend).
     * @param product Symbol produktu, np. "EUR/USD".
     * @return Kwotowanie; bez bid/ask, jeśli brak danych.
     */
    LiveQuote liveQuote(const std::string& product) const;

    void managedAccounts(const std::string& accountsList) override;
    void contractDetails(
        int reqId, const ContractDetails& contractDetails) override;
    void orderStatus(
        int orderId, const std::string& status, Decimal filled,
        Decimal remaining, double avgFillPrice, long long permId,
        int parentId, double lastFillPrice, int clientId,
        const std::string& whyHeld, double mktCapPrice) override;
    void openOrder(
        int orderId, const Contract& contract, const Order& order,
        const OrderState& orderState) override;
    void openOrderEnd() override;
    void execDetails(
        int reqId, const Contract& contract,
        const Execution& execution) override;
    void execDetailsEnd(int reqId) override;
    void commissionAndFeesReport(
        const CommissionAndFeesReport& report) override;

    /**
     * Potwierdza gotowość API po otrzymaniu odpowiedzi nextValidId.
     * @param orderId Identyfikator następnego zlecenia, w tym miejscu nieużywany.
     */
    void nextValidId(int orderId) override;

    /**
     * Zapisuje błąd API i kończy nieudaną próbę nawiązywania połączenia.
     * @param id Identyfikator żądania powiązanego z błędem.
     * @param errorTimeMs Czas błędu przekazany przez serwer.
     * @param errorCode Kod błędu lub ostrzeżenia IBKR.
     * @param errorString Tekst błędu lub ostrzeżenia.
     * @param advancedOrderRejectJson Szczegóły odrzucenia zlecenia, jeśli występują.
     */
    void error(
        int id,
        long long errorTimeMs,
        int errorCode,
        const std::string& errorString,
        const std::string& advancedOrderRejectJson) override;

    /**
     * Aktualizuje status po zamknięciu socketu przez Gateway.
     */
    void connectionClosed() override;

    /**
     * Odbiera początkowe świece historyczne dla aktywnego żądania.
     */
    void historicalData(int requestId, const Bar& bar) override;

    /**
     * Odbiera aktualizację ostatniej, jeszcze tworzonej świecy.
     */
    void historicalDataUpdate(int requestId, const Bar& bar) override;

    /**
     * Zakończenie początkowej historii dla aktywnego żądania.
     */
    void historicalDataEnd(
        int requestId,
        const std::string& startDateStr,
        const std::string& endDateStr) override;

    /**
     * Aktualizuje najlepszą cenę bid lub ask otrzymaną z rynku.
     */
    void tickPrice(
        int requestId,
        TickType tickType,
        double price,
        const TickAttrib& attrib) override;

private:
    /**
     * Przechowuje części świecy historycznej do połączenia po znaczniku czasu.
     */
    struct HistoricalPollCandle {
        IBKRCandleData candle;
        bool candleAvailable = false;
        bool bidAvailable = false;
        double bid = 0.0;
        bool askAvailable = false;
        double ask = 0.0;
    };

    /**
     * Prowadzi protokół IBKR i przetwarza odpowiedzi serwera w wątku roboczym.
     * @param host Adres serwera Gateway.
     * @param port Port API Gateway.
     * @param clientId Identyfikator sesji klienta API.
     */
    void runConnection(std::string host, int port, int clientId);

    /**
     * Wykonuje pojedynczą sesję socketu i porządkuje jej zasoby.
     * @param host Adres serwera Gateway.
     * @param port Port API Gateway.
     * @param clientId Identyfikator sesji klienta API.
     */
    void runConnectionAttempt(
        std::string host, int port, int clientId);

    /**
     * Zmienia status i powiadamia obserwatora poza blokadą mutexu.
     * @param state Nowy stan połączenia.
     * @param message Komunikat wyświetlany użytkownikowi.
     */
    void updateStatus(
        IBGatewayConnectionState state, std::string message);

    /**
     * Ustawia komunikat świecy i powiadamia widok o zmianie.
     */
    void updateCandleMessage(std::string message);

    /**
     * Budzi wątek zapisów po dodaniu świecy do kolejki.
     */
    void persistNextCompletedCandle();

    /**
     * Zapisuje zamknięte świece, zachowując osobną kolejkę dla każdego symbolu.
     */
    void runCandleSaveWorker();

    /**
     * Dodaje świecę do kolejki symbolu; wywołujący musi trzymać statusMutex_.
     * @param candle Zamknięta świeca oczekująca na potwierdzenie API.
     */
    void enqueueCompletedCandle(IBKRCandleData candle);

    /**
     * Przenosi zamknięte świece z bufora symboli do kolejki zapisu.
     */
    void flushClosedPendingCandles();

    /**
     * Kończy jedną serię odczytu i zapisuje najnowszą kompletną świecę.
     * @param requestId Identyfikator zakończonego żądania IBKR.
     */
    void finishHistoricalPollRequest(int requestId);

    /**
     * Zatrzymuje synchronizację historii i pokazuje jej przyczynę.
     * @param message Komunikat błędu lub przerwania do pokazania użytkownikowi.
     * @throws std::bad_alloc, jeśli nie można zapisać komunikatu błędu.
     */
    void failHistorySync(std::string message);

    /**
     * Pomija instrument, którego żądanie historii odrzuciło IBKR.
     * @param message Komunikat błędu zwrócony przez IBKR.
     */
    void skipCurrentHistoryInstrument(std::string message);

    /**
     * Ustawia komunikat kwotowań i powiadamia widok o zmianie.
     */
    void updateQuoteMessage(std::string message);

    /**
     * Powiadamia widok, gdy zmieniły się dane świecy lub jej komunikat.
     */
    void notifyStatusChanged();

    /**
     * Zwraca true dla komunikatów IBKR informujących o stanie farm serwerów.
     * @param errorCode Kod błędu lub ostrzeżenia IBKR.
     * @return true, jeśli komunikat jest informacyjny.
     */
    static bool isInformationalError(int errorCode);

    EReaderOSSignal readerSignal_{250};
    std::atomic<bool> stopRequested_{false};
    std::atomic<bool> connectionWasEstablished_{false};
    mutable std::mutex statusMutex_;
    IBGatewayConnectionStatus status_;
    IBGatewayOneMinuteCandle candle_;
    IBGatewayQuoteSnapshot quote_;
    // Backend: przechowuje osobne kwotowania dla każdego instrumentu z rejestru.
    std::unordered_map<std::string, IBGatewayQuoteSnapshot>
        quotesBySymbol_;
    // Backend: buforuje osobną, aktualnie tworzoną świecę każdego instrumentu.
    std::unordered_map<std::string, IBKRCandleData> pendingCandlesBySymbol_;
    // Backend: zapamiętuje czasy już zakolejkowanych świec dla każdego symbolu.
    std::unordered_map<std::string, std::int64_t>
        lastCompletedCandleTimestampBySymbol_;
    // Backend: oddziela kolejność zapisów i ponowień dla każdego instrumentu.
    std::unordered_map<std::string, std::deque<IBKRCandleData>>
        completedCandlesPendingSaveBySymbol_;
    std::deque<std::string> candleSaveReadySymbols_;
    std::unordered_map<std::string, std::chrono::steady_clock::time_point>
        candleSaveRetryAtBySymbol_;
    std::unordered_map<std::string, std::size_t>
        candleSaveRetryCountBySymbol_;
    std::condition_variable candleSaveCondition_;
    bool candleSaveWorkerStopRequested_ = false;
    bool marketConnectivityAvailable_ = true;
    bool marketDataFarmAvailable_ = true;
    bool historicalDataFarmAvailable_ = true;
    bool subscriptionsNeedResubscription_ = false;
    std::chrono::steady_clock::time_point connectionEstablishedAt_{};
    // Backend: łączy OHLC, BID i ASK według dokładnego czasu świecy.
    std::unordered_map<
        std::string,
        std::unordered_map<std::int64_t, HistoricalPollCandle>>
        historicalPollCandlesBySymbol_;
    std::unordered_map<std::string, std::unordered_set<int>>
        pendingHistoricalPollRequestIdsBySymbol_;
    std::unordered_map<std::string, bool> historicalPollInProgressBySymbol_;
    std::unordered_map<std::string, std::chrono::steady_clock::time_point>
        nextHistoricalPollAtBySymbol_;
    std::unordered_map<std::string, std::chrono::steady_clock::time_point>
        historicalPollDeadlineBySymbol_;
    std::unordered_set<std::string>
        instrumentsWithoutMarketDataPermissions_;
    bool historySyncRequested_ = false;
    bool historySyncInProgress_ = false;
    int historySyncRequestId_ = 0;
    int nextHistorySyncRequestId_ = 10000;
    std::size_t historySyncInstrumentIndex_ = 0;
    std::size_t historySyncSavedCandleCount_ = 0;
    std::size_t historySyncSkippedInstrumentCount_ = 0;
    std::int64_t historySyncCursorTimestampUtc_ = 0;
    std::int64_t historySyncCurrentChunkEndUtc_ = 0;
    std::int64_t historySyncTargetTimestampUtc_ = 0;
    std::int64_t historySyncBackfillStartUtc_ = 0;
    bool historySyncBackfill_ = false;
    bool historySyncInstrumentPrepared_ = false;
    std::string historySyncSymbol_;
    std::vector<IBKRCandleData> historySyncCandles_;
    std::chrono::steady_clock::time_point historySyncDeadline_{};
    StatusChangedCallback statusChangedCallback_;
    SignalSavedCallback signalSavedCallback_;
    std::thread connectionThread_;
    std::array<std::thread, 2> candleSaveThreads_;
    std::unique_ptr<IBKRTradingEngine> tradingEngine_;
};
