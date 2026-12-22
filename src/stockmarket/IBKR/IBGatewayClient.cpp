#define WIN32_LEAN_AND_MEAN
#include <windows.h>

#include "IBGatewayClient.h"

#include "CandleHistoryClient.h"
#include "Decimal.h"
#include "EClientSocket.h"
#include "EReader.h"
#include "ErrorLogger.h"
#include "IBKRTradingEngine.h"

#include <algorithm>
#include <array>
#include <charconv>
#include <cctype>
#include <chrono>
#include <cmath>
#include <iomanip>
#include <exception>
#include <memory>
#include <sstream>
#include <stdexcept>
#include <system_error>
#include <utility>

// Backend
namespace {

constexpr auto connectionHandshakeTimeout = std::chrono::seconds(15);
constexpr auto candleSaveRetryDelay = std::chrono::seconds(5);
constexpr auto delayedHistoricalPollInterval = std::chrono::seconds(60);
constexpr auto historicalPollResponseTimeout = std::chrono::seconds(45);
constexpr auto historySyncResponseTimeout = std::chrono::seconds(60);
constexpr auto historicalPacingWindow = std::chrono::minutes(1);
constexpr auto historicalRequestGroupSpacing = std::chrono::seconds(1);
constexpr int eurUsdHistoricalRequestId = 9251;
constexpr int eurUsdQuoteRequestId = 9252;
constexpr std::size_t maximumHistoryCandlesPerInstrument = 1000;
constexpr std::size_t maximumHistoricalRequestsPerWindow = 60;
constexpr std::int64_t secondsPerDay = 24 * 60 * 60;
constexpr std::int64_t historySyncLookbackSeconds = 7 * secondsPerDay;

/**
 * Opisuje kontrakt, ustawienia świec i symbol używany przez lokalną bazę.
 */
struct IBKRInstrumentDefinition {
    int historicalRequestId;
    int quoteRequestId;
    const char* databaseSymbol;
    const char* contractSymbol;
    const char* securityType;
    const char* exchange;
    const char* currency;
    const char* whatToShow;
    bool useRegularTradingHours;
    bool rollQuarterly = false;
    int marketDataType = 1;
    bool pollHistoricalData = false;
    int bidHistoricalRequestId = 0;
    int askHistoricalRequestId = 0;
};

enum class HistoricalPollSeries {
    None,
    Candle,
    Bid,
    Ask
};

// Rejestr musi odpowiadać instrumentom z market_products.py.
constexpr std::array<IBKRInstrumentDefinition, 8> ibkrInstrumentRegistry{{
    {
        9251, 9252, "EUR/USD", "EUR", "CASH", "IDEALPRO", "USD",
        "MIDPOINT", false},
    {
        9253, 9258, "USD/MXN", "USD", "CASH", "IDEALPRO", "MXN",
        "MIDPOINT", false},
    {
        9254, 9259, "USD/JPY", "USD", "CASH", "IDEALPRO", "JPY",
        "MIDPOINT", false},
    {
        9255, 9260, "XAU/USD", "XAUUSD", "CMDTY", "SMART", "USD",
        "MIDPOINT", false},
    // Świece rynku krypto wymagają typu AGGTRADES w IBKR.
    {
        9256, 0, "BTC/USD", "BTC", "CRYPTO", "PAXOS", "USD", "AGGTRADES",
        false, false, 1, true},
    {9257, 0, "AAPL", "AAPL", "STK", "SMART", "USD", "TRADES", true},
    // Dane indeksowe DAX pobieramy z opóźnionego strumienia IBKR.
    {
        9261, 9262, "GER30", "IBDE40", "CFD", "SMART", "EUR", "MIDPOINT",
        false, false, 3, true, 9265, 9266},
    // Kontrakt ES używa danych opóźnionych, jeśli konto nie ma subskrypcji live.
    {
            9263, 9264, "ES", "ES", "FUT", "CME", "USD", "TRADES", false,
            true, 3, true, 9267, 9268},
}};

/**
 * Zwraca identyfikatory świecy oraz skonfigurowanych serii BID i ASK.
 * @param instrument Konfiguracja instrumentu odczytywanego cyklicznie.
 * @return Identyfikatory żądań OHLC, BID i ASK; brakujące serie mają ID 0.
 */
std::array<int, 3> historicalPollRequestIds(
    const IBKRInstrumentDefinition& instrument) {
    return {
        instrument.historicalRequestId,
        instrument.bidHistoricalRequestId,
        instrument.askHistoricalRequestId};
}

/**
 * Rozpoznaje typ serii historycznej na podstawie identyfikatora żądania.
 * @param instrument Konfiguracja instrumentu.
 * @param requestId Identyfikator żądania z odpowiedzi IBKR.
 * @return Rodzaj serii albo None, jeśli żądanie nie należy do pollera.
 */
HistoricalPollSeries historicalPollSeriesForRequestId(
    const IBKRInstrumentDefinition& instrument, int requestId) {
    if (requestId == instrument.historicalRequestId) {
        return HistoricalPollSeries::Candle;
    }
    if (instrument.bidHistoricalRequestId != 0 &&
        requestId == instrument.bidHistoricalRequestId) {
        return HistoricalPollSeries::Bid;
    }
    if (instrument.askHistoricalRequestId != 0 &&
        requestId == instrument.askHistoricalRequestId) {
        return HistoricalPollSeries::Ask;
    }
    return HistoricalPollSeries::None;
}

/**
 * Wypełnia kontrakt IBKR danymi z rejestru instrumentów.
 * @param contract Kontrakt, który ma zostać przygotowany do żądania IBKR.
 * @param instrument Konfiguracja pobieranego instrumentu.
 * @param contractMonth Miesiąc kontraktu futures w formacie YYYYMM.
 * @throws std::invalid_argument Jeśli kontrakt z automatycznym rolowaniem nie
 *     otrzymał miesiąca wygaśnięcia.
 */
void configureContract(
    Contract& contract,
    const IBKRInstrumentDefinition& instrument,
    const std::string& contractMonth) {
    contract.symbol = instrument.contractSymbol;
    contract.secType = instrument.securityType;
    contract.exchange = instrument.exchange;
    contract.currency = instrument.currency;
    if (instrument.rollQuarterly) {
        if (contractMonth.empty()) {
            throw std::invalid_argument(
                "Nie podano miesiąca kontraktu futures ES.");
        }
        contract.lastTradeDateOrContractMonth = contractMonth;
        contract.multiplier = "50";
    }
}

/**
 * Formatuje rok i miesiąc dla pola kontraktu futures IBKR.
 * @param contractYear Rok kontraktu.
 * @param monthNumber Numer miesiąca kontraktu.
 * @return Tekst w formacie YYYYMM.
 */
std::string formatFuturesContractMonth(
    std::chrono::year contractYear, unsigned monthNumber) {
    std::ostringstream result;
    result << static_cast<int>(contractYear) << std::setw(2)
           << std::setfill('0') << monthNumber;
    return result.str();
}

/**
 * Wybiera najbliższy kwartalny kontrakt ES przed datą rolowania.
 * Kontrakt zmienia się osiem dni przed trzecią piątką marca, czerwca,
 * września lub grudnia, licząc daty kalendarzowe UTC.
 * @param currentTime Aktualny czas systemowy.
 * @return Miesiąc aktywnego kontraktu w formacie YYYYMM.
 */
std::string activeQuarterlyFutureContractMonth(
    std::chrono::system_clock::time_point currentTime) {
    using namespace std::chrono;

    const sys_days currentDate = floor<days>(currentTime);
    const year_month_day calendarDate{currentDate};
    constexpr std::array<unsigned, 4> quarterMonths{3, 6, 9, 12};

    for (const unsigned monthNumber : quarterMonths) {
        const year_month_day firstDay{
            calendarDate.year(), month{monthNumber}, day{1}};
        const unsigned firstWeekday =
            weekday{sys_days{firstDay}}.c_encoding();
        const unsigned daysUntilFriday =
            (5U + 7U - firstWeekday) % 7U;
        const year_month_day thirdFriday{
            calendarDate.year(),
            month{monthNumber},
            day{1U + daysUntilFriday + 14U}};
        const sys_days rollDate =
            sys_days{thirdFriday} - days{8};

        if (currentDate < rollDate) {
            return formatFuturesContractMonth(
                calendarDate.year(), monthNumber);
        }
    }

    return formatFuturesContractMonth(
        calendarDate.year() + years{1}, quarterMonths.front());
}

/**
 * Znajduje konfigurację instrumentu po identyfikatorze strumienia IBKR.
 * @param requestId Identyfikator żądania świec zwrócony przez IBKR.
 * @return Wskaźnik do konfiguracji albo nullptr dla innego żądania.
 */
const IBKRInstrumentDefinition* findInstrumentByRequestId(int requestId) {
    for (const IBKRInstrumentDefinition& instrument :
         ibkrInstrumentRegistry) {
        if (historicalPollSeriesForRequestId(instrument, requestId) !=
            HistoricalPollSeries::None) {
            return &instrument;
        }
    }
    return nullptr;
}

/**
 * Znajduje konfigurację instrumentu po identyfikatorze kwotowań IBKR.
 * @param requestId Identyfikator żądania kwotowań zwrócony przez IBKR.
 * @return Wskaźnik do konfiguracji albo nullptr dla innego żądania.
 */
const IBKRInstrumentDefinition* findInstrumentByQuoteRequestId(int requestId) {
    for (const IBKRInstrumentDefinition& instrument :
         ibkrInstrumentRegistry) {
        if (instrument.quoteRequestId != 0 &&
            instrument.quoteRequestId == requestId) {
            return &instrument;
        }
    }
    return nullptr;
}

/**
 * Odczytuje wolumen z paska i pomija ujemny znacznik braku danych IBKR.
 * @param bar Pasek otrzymany z API IBKR.
 * @return Wolumen jako tekst albo pusty tekst, jeśli IBKR go nie podało.
 */
std::string formatIbkrVolume(const Bar& bar) {
    std::string volume = DecimalFunctions::decimalToString(bar.volume);
    if (!volume.empty() && volume.front() == '-') {
        volume.clear();
    }
    return volume;
}

/**
 * Odczytuje czas świecy IBKR jako znacznik Unix i zaokrągla go do pełnej minuty.
 * @param value Tekstowy znacznik czasu odebrany od IBKR.
 * @param timestampUtc Otrzymuje czas otwarcia świecy w sekundach UTC.
 * @return true, jeśli wartość jest dodatnim znacznikiem Unix.
 */
bool parseIbkrTimestamp(
    const std::string& value, std::int64_t& timestampUtc) {
    std::int64_t parsedTimestamp = 0;
    const auto result = std::from_chars(
        value.data(), value.data() + value.size(), parsedTimestamp);
    if (result.ec != std::errc{} ||
        result.ptr != value.data() + value.size() ||
        parsedTimestamp <= 0) {
        return false;
    }

    const auto minute = std::chrono::floor<std::chrono::minutes>(
        std::chrono::seconds{parsedTimestamp});
    timestampUtc = std::chrono::duration_cast<std::chrono::seconds>(
        minute).count();
    return true;
}

/**
 * Formatuje czas UTC świecy według strefy ustawionej w systemie Windows.
 * @param timestampUtc Czas otwarcia świecy w sekundach UTC.
 * @param formattedTimestamp Otrzymuje czas w lokalnym formacie daty i godziny.
 * @return true, jeśli system przeliczył czas na swoją strefę czasową.
 */
bool formatLocalTimestamp(
    std::int64_t timestampUtc, std::string& formattedTimestamp) {
    const std::chrono::sys_seconds timestamp{
        std::chrono::seconds{timestampUtc}};
    const auto day = std::chrono::floor<std::chrono::days>(timestamp);
    const std::chrono::year_month_day date{day};
    if (!date.ok()) {
        return false;
    }
    const std::chrono::hh_mm_ss time{timestamp - day};
    SYSTEMTIME utcTime{};
    utcTime.wYear = static_cast<WORD>(static_cast<int>(date.year()));
    utcTime.wMonth =
        static_cast<WORD>(static_cast<unsigned int>(date.month()));
    utcTime.wDay = static_cast<WORD>(static_cast<unsigned int>(date.day()));
    utcTime.wHour = static_cast<WORD>(time.hours().count());
    utcTime.wMinute = static_cast<WORD>(time.minutes().count());
    utcTime.wSecond = static_cast<WORD>(time.seconds().count());

    TIME_ZONE_INFORMATION localTimeZone{};
    if (GetTimeZoneInformation(&localTimeZone) == TIME_ZONE_ID_INVALID) {
        return false;
    }
    SYSTEMTIME localTime{};
    if (!SystemTimeToTzSpecificLocalTime(
            &localTimeZone, &utcTime, &localTime)) {
        return false;
    }

    std::ostringstream result;
    result << std::setfill('0')
           << std::setw(4) << localTime.wYear << '-'
           << std::setw(2) << localTime.wMonth << '-'
           << std::setw(2) << localTime.wDay << ' '
           << std::setw(2) << localTime.wHour << ':'
           << std::setw(2) << localTime.wMinute << ':'
           << std::setw(2) << localTime.wSecond;
    formattedTimestamp = result.str();
    return true;
}

/**
 * Formatuje czas końca zakresu historii IBKR w formacie jawnie UTC.
 * @param timestampUtc Czas końca zakresu w sekundach od epoki Unix.
 * @param formattedTimestamp Otrzymuje tekst w formacie wymaganym przez IBKR.
 * @return true, jeśli data mieści się w obsługiwanym zakresie kalendarza.
 */
bool formatIbkrEndDateTime(
    std::int64_t timestampUtc, std::string& formattedTimestamp) {
    const std::chrono::sys_seconds timestamp{
        std::chrono::seconds{timestampUtc}};
    const auto day = std::chrono::floor<std::chrono::days>(timestamp);
    const std::chrono::year_month_day date{day};
    if (!date.ok()) {
        return false;
    }
    const std::chrono::hh_mm_ss time{timestamp - day};
    std::ostringstream result;
    result << std::setfill('0')
           << std::setw(4) << static_cast<int>(date.year())
           << std::setw(2) << static_cast<unsigned int>(date.month())
           << std::setw(2) << static_cast<unsigned int>(date.day()) << ' '
           << std::setw(2) << time.hours().count() << ':'
           << std::setw(2) << time.minutes().count() << ':'
           << std::setw(2) << time.seconds().count() << " UTC";
    formattedTimestamp = result.str();
    return true;
}

/**
 * Przygotowuje czytelny opis błędu zwróconego przez oficjalne API IBKR.
 * @param errorCode Kod błędu przekazany przez IBKR.
 * @param errorString Tekst komunikatu przekazany przez IBKR.
 * @return Komunikat zawierający kod i opis błędu.
 * @throws std::bad_alloc, jeśli nie można przydzielić pamięci na tekst.
 */
std::string makeApiErrorMessage(
    int errorCode, const std::string& errorString) {
    std::ostringstream message;
    message << "IBKR API zgłosiło błąd " << errorCode << ": "
            << errorString;
    return message.str();
}

} // namespace

/**
 * Zatrzymuje połączenie przed zniszczeniem sygnału i danych statusu.
 */
IBGatewayClient::~IBGatewayClient() {
    disconnect();
    {
        const std::lock_guard<std::mutex> lock(statusMutex_);
        candleSaveWorkerStopRequested_ = true;
    }
    candleSaveCondition_.notify_all();
    for (std::thread& saveThread : candleSaveThreads_) {
        if (saveThread.joinable() &&
            saveThread.get_id() != std::this_thread::get_id()) {
            saveThread.join();
        }
    }
}

/**
 * Sprawdza ustawienia i uruchamia wątek obsługujący sesję IBKR.
 */
bool IBGatewayClient::connect(
    const std::string& host,
    int port,
    int clientId,
    std::string& errorMessage) {
    errorMessage.clear();
    if (host.empty()) {
        errorMessage = "Adres IB Gateway nie może być pusty.";
        return false;
    }
    if (port < 1 || port > 65535) {
        errorMessage = "Port IB Gateway musi należeć do zakresu 1-65535.";
        return false;
    }
    if (clientId < 0) {
        errorMessage = "Identyfikator klienta API nie może być ujemny.";
        return false;
    }

    const IBGatewayConnectionStatus currentStatus = status();
    if (currentStatus.state == IBGatewayConnectionState::Connecting ||
        currentStatus.state == IBGatewayConnectionState::Connected ||
        currentStatus.state == IBGatewayConnectionState::Disconnecting) {
        errorMessage = "Połączenie z IB Gateway jest już aktywne.";
        return false;
    }
    if (connectionThread_.joinable()) {
        connectionThread_.join();
    }

    stopRequested_.store(false);
    connectionWasEstablished_.store(false);
    updateStatus(
        IBGatewayConnectionState::Connecting,
        "Łączenie z IB Gateway...");
    {
        const std::lock_guard<std::mutex> lock(statusMutex_);
        candle_ = {};
        candle_.message =
            "Łączenie z IB Gateway przed pobraniem świecy...";
        pendingCandlesBySymbol_.clear();
        marketConnectivityAvailable_ = true;
        marketDataFarmAvailable_ = true;
        historicalDataFarmAvailable_ = true;
        subscriptionsNeedResubscription_ = false;
        connectionEstablishedAt_ = {};
        historicalPollCandlesBySymbol_.clear();
        pendingHistoricalPollRequestIdsBySymbol_.clear();
        historicalPollInProgressBySymbol_.clear();
        historicalPollDeadlineBySymbol_.clear();
        instrumentsWithoutMarketDataPermissions_.clear();
        nextHistoricalPollAtBySymbol_.clear();
        quote_ = {};
        quote_.message = "Oczekiwanie na kwotowania bid/ask z IBKR.";
        quotesBySymbol_.clear();
        historySyncRequested_ = false;
        historySyncInProgress_ = false;
        historySyncRequestId_ = 0;
        historySyncInstrumentIndex_ = 0;
        historySyncSavedCandleCount_ = 0;
        historySyncSkippedInstrumentCount_ = 0;
        historySyncCursorTimestampUtc_ = 0;
        historySyncCurrentChunkEndUtc_ = 0;
        historySyncTargetTimestampUtc_ = 0;
        historySyncBackfillStartUtc_ = 0;
        historySyncBackfill_ = false;
        historySyncInstrumentPrepared_ = false;
        historySyncSymbol_.clear();
        historySyncCandles_.clear();
        historySyncDeadline_ = {};
    }
    notifyStatusChanged();
    try {
        if (std::any_of(
                candleSaveThreads_.begin(),
                candleSaveThreads_.end(),
                [](const std::thread& worker) {
                    return !worker.joinable();
                })) {
            {
                const std::lock_guard<std::mutex> lock(statusMutex_);
                candleSaveWorkerStopRequested_ = false;
            }
            for (std::thread& saveThread : candleSaveThreads_) {
                if (!saveThread.joinable()) {
                    saveThread = std::thread(
                        &IBGatewayClient::runCandleSaveWorker, this);
                }
            }
        }
        connectionThread_ = std::thread(
            &IBGatewayClient::runConnection,
            this,
            host,
            port,
            clientId);
    } catch (const std::system_error& exception) {
        errorMessage =
            "Nie można uruchomić wątku połączenia IBKR: " +
            std::string(exception.what());
        updateStatus(IBGatewayConnectionState::Error, errorMessage);
        return false;
    }
    return true;
}

/**
 * Wysyła sygnał do pętli odczytu i porządkuje zakończenie wątku.
 */
void IBGatewayClient::disconnect() {
    if (!connectionThread_.joinable()) {
        updateStatus(
            IBGatewayConnectionState::Disconnected,
            "Rozłączono.");
        return;
    }

    stopRequested_.store(true);
    updateStatus(
        IBGatewayConnectionState::Disconnecting,
        "Rozłączanie z IB Gateway...");
    readerSignal_.issueSignal();
    if (connectionThread_.get_id() != std::this_thread::get_id()) {
        connectionThread_.join();
    }
    updateStatus(
        IBGatewayConnectionState::Disconnected,
        "Rozłączono.");
}

/**
 * Przyjmuje jedno zlecenie synchronizacji historii dla całego rejestru.
 */
bool IBGatewayClient::requestHistorySync(std::string& errorMessage) {
    errorMessage.clear();
    if (status().state != IBGatewayConnectionState::Connected) {
        errorMessage = "Połącz się z IB Gateway przed synchronizacją historii.";
        return false;
    }

    {
        const std::lock_guard<std::mutex> lock(statusMutex_);
        if (historySyncInProgress_) {
            errorMessage = "Synchronizacja historii IBKR już trwa.";
            return false;
        }
        historySyncRequested_ = true;
        historySyncInProgress_ = true;
        historySyncRequestId_ = 0;
        historySyncDeadline_ = {};
        historySyncInstrumentIndex_ = 0;
        historySyncSavedCandleCount_ = 0;
        historySyncSkippedInstrumentCount_ = 0;
        historySyncCursorTimestampUtc_ = 0;
        historySyncCurrentChunkEndUtc_ = 0;
        historySyncTargetTimestampUtc_ = 0;
        historySyncBackfillStartUtc_ = 0;
        historySyncBackfill_ = false;
        historySyncInstrumentPrepared_ = false;
        historySyncSymbol_.clear();
        historySyncCandles_.clear();
        candle_.message = "Przygotowywanie synchronizacji historii IBKR...";
    }
    readerSignal_.issueSignal();
    notifyStatusChanged();
    return true;
}

/**
 * Odczytuje stan synchronizacji pod tą samą blokadą co jej dane.
 */
bool IBGatewayClient::historySyncInProgress() const {
    const std::lock_guard<std::mutex> lock(statusMutex_);
    return historySyncInProgress_;
}

/**
 * Zwraca kopię statusu chronioną blokadą.
 */
IBGatewayConnectionStatus IBGatewayClient::status() const {
    const std::lock_guard<std::mutex> lock(statusMutex_);
    return status_;
}

/**
 * Zwraca kopię świecy chronioną tą samą blokadą co status połączenia.
 */
IBGatewayOneMinuteCandle IBGatewayClient::candleSnapshot() const {
    const std::lock_guard<std::mutex> lock(statusMutex_);
    return candle_;
}

/**
 * Zwraca kopię kwotowań chronioną blokadą.
 */
IBGatewayQuoteSnapshot IBGatewayClient::quoteSnapshot() const {
    const std::lock_guard<std::mutex> lock(statusMutex_);
    return quote_;
}

/**
 * Podmienia funkcję powiadamiającą o zmianie statusu.
 */
void IBGatewayClient::setStatusChangedCallback(
    StatusChangedCallback callback) {
    const std::lock_guard<std::mutex> lock(statusMutex_);
    statusChangedCallback_ = std::move(callback);
}

/**
 * Podmienia funkcję odtwarzającą dźwięk dla nowych sygnałów.
 */
void IBGatewayClient::setSignalSavedCallback(SignalSavedCallback callback) {
    const std::lock_guard<std::mutex> lock(statusMutex_);
    signalSavedCallback_ = std::move(callback);
}

/**
 * Tworzy silnik zleceń na istniejącym połączeniu (Backend).
 * Silnik jest tworzony raz; wywołanie po connect() nie jest bezpieczne,
 * bo wątek połączenia odczytuje wskaźnik bez blokady.
 */
IBKRTradingEngine& IBGatewayClient::enableTrading(OrderEventSink& sink) {
    if (tradingEngine_ != nullptr) {
        return *tradingEngine_;
    }
    // Do zleceń dopuszczamy tylko instrumenty z kwotowaniem bid/ask na żywo;
    // dane opóźnione (GER30, ES) nie nadają się do składania zleceń.
    std::vector<std::string> products;
    for (const IBKRInstrumentDefinition& instrument : ibkrInstrumentRegistry) {
        if (instrument.quoteRequestId != 0 && instrument.marketDataType == 1) {
            products.emplace_back(instrument.databaseSymbol);
        }
    }
    IBKRTradingEngine::ContractFactory contractFactory =
        [](const std::string& product, Contract& contract) {
            for (const IBKRInstrumentDefinition& instrument :
                 ibkrInstrumentRegistry) {
                if (instrument.quoteRequestId != 0 &&
                    instrument.marketDataType == 1 &&
                    product == instrument.databaseSymbol) {
                    configureContract(contract, instrument, std::string());
                    return true;
                }
            }
            return false;
        };
    IBKRTradingEngine::MidLookup midLookup =
        [this](const std::string& pair) {
            const LiveQuote quote = liveQuote(pair);
            if (!quote.bidAvailable || !quote.askAvailable) {
                return 0.0;
            }
            return (quote.bid + quote.ask) / 2.0;
        };
    tradingEngine_ = std::make_unique<IBKRTradingEngine>(
        sink, std::move(contractFactory), std::move(products),
        std::move(midLookup));
    return *tradingEngine_;
}

/**
 * Zwraca kwotowanie produktu; czas odbioru to starszy z ticków bid i ask,
 * aby jedna nieświeża strona nie była ukryta przez świeżą drugą.
 */
LiveQuote IBGatewayClient::liveQuote(const std::string& product) const {
    LiveQuote result;
    {
        const std::lock_guard<std::mutex> lock(statusMutex_);
        const auto found = quotesBySymbol_.find(product);
        if (found == quotesBySymbol_.end()) {
            return result;
        }
        const IBGatewayQuoteSnapshot& quote = found->second;
        result.bidAvailable = quote.bidAvailable;
        result.askAvailable = quote.askAvailable;
        result.delayed = quote.delayed;
        result.bid = quote.bid;
        result.ask = quote.ask;
        if (quote.bidAvailable && quote.askAvailable) {
            result.receivedAtUtcMs = std::min(
                quote.bidReceivedAtUtcMs, quote.askReceivedAtUtcMs);
        }
    }
    if (tradingEngine_ != nullptr) {
        result.minTick = tradingEngine_->contractSpec(product).minTick;
    }
    return result;
}

void IBGatewayClient::managedAccounts(const std::string& accountsList) {
    if (tradingEngine_ != nullptr) {
        tradingEngine_->onManagedAccounts(accountsList);
    }
}

void IBGatewayClient::contractDetails(
    int reqId, const ContractDetails& contractDetails) {
    if (tradingEngine_ != nullptr) {
        tradingEngine_->onContractDetails(reqId, contractDetails);
    }
}

void IBGatewayClient::orderStatus(
    int orderId, const std::string& status, Decimal filled,
    Decimal remaining, double avgFillPrice, long long permId, int parentId,
    double lastFillPrice, int clientId, const std::string& whyHeld,
    double mktCapPrice) {
    static_cast<void>(avgFillPrice);
    static_cast<void>(lastFillPrice);
    static_cast<void>(clientId);
    static_cast<void>(whyHeld);
    static_cast<void>(mktCapPrice);
    if (tradingEngine_ != nullptr) {
        tradingEngine_->onOrderStatus(
            orderId, status, filled, remaining, permId, parentId);
    }
}

void IBGatewayClient::openOrder(
    int orderId, const Contract& contract, const Order& order,
    const OrderState& orderState) {
    static_cast<void>(orderState);
    if (tradingEngine_ != nullptr) {
        tradingEngine_->onOpenOrder(orderId, contract, order);
    }
}

void IBGatewayClient::openOrderEnd() {
    if (tradingEngine_ != nullptr) {
        tradingEngine_->onOpenOrderEnd();
    }
}

void IBGatewayClient::execDetails(
    int reqId, const Contract& contract, const Execution& execution) {
    if (tradingEngine_ != nullptr) {
        tradingEngine_->onExecDetails(reqId, contract, execution);
    }
}

void IBGatewayClient::execDetailsEnd(int reqId) {
    static_cast<void>(reqId);
    if (tradingEngine_ != nullptr) {
        tradingEngine_->onExecDetailsEnd();
    }
}

void IBGatewayClient::commissionAndFeesReport(
    const CommissionAndFeesReport& report) {
    if (tradingEngine_ != nullptr) {
        tradingEngine_->onCommission(report);
    }
}

/**
 * Oznacza połączenie jako gotowe po zakończeniu uzgadniania protokołu.
 */
void IBGatewayClient::nextValidId(int orderId) {
    if (tradingEngine_ != nullptr) {
        tradingEngine_->onNextValidId(orderId);
    }
    if (!stopRequested_.load() &&
        status().state == IBGatewayConnectionState::Connecting) {
        connectionWasEstablished_.store(true);
        {
            const std::lock_guard<std::mutex> lock(statusMutex_);
            connectionEstablishedAt_ = std::chrono::steady_clock::now();
        }
        updateStatus(
            IBGatewayConnectionState::Connected,
            "Połączono z IB Gateway.");
    }
}

/**
 * Rozdziela błędy inicjalizacji od informacyjnych komunikatów Gateway.
 */
void IBGatewayClient::error(
    int id,
    long long errorTimeMs,
    int errorCode,
    const std::string& errorString,
    const std::string& advancedOrderRejectJson) {
    static_cast<void>(advancedOrderRejectJson);
    if (tradingEngine_ != nullptr) {
        tradingEngine_->onError(id, errorCode, errorString);
    }

    const std::string message =
        makeApiErrorMessage(errorCode, errorString) +
        " (request_id=" + std::to_string(id) +
        ", error_time_ms=" + std::to_string(errorTimeMs) + ")";
    if (errorCode == 1100) {
        {
            const std::lock_guard<std::mutex> lock(statusMutex_);
            marketConnectivityAvailable_ = false;
        }
        ErrorLogger::warning(
            message + " Połączenie socketowe pozostaje aktywne; "
            "oczekiwanie na komunikat odzyskania.");
        if (status().state == IBGatewayConnectionState::Connected) {
            updateStatus(
                IBGatewayConnectionState::Connected,
                "Utracono łączność danych IBKR; oczekiwanie na odzyskanie.");
        }
        return;
    }
    if (errorCode == 1101 || errorCode == 1102) {
        {
            const std::lock_guard<std::mutex> lock(statusMutex_);
            marketConnectivityAvailable_ = true;
            if (errorCode == 1101) {
                subscriptionsNeedResubscription_ = true;
            }
        }
        ErrorLogger::warning(
            message +
            (errorCode == 1101
                 ? " Dane nie zostały zachowane; strumienie zostaną "
                   "ponownie zasubskrybowane."
                 : " Zachowane dane i aktywne subskrypcje pozostają "
                   "bez zmian."));
        if (status().state == IBGatewayConnectionState::Connected) {
            updateStatus(
                IBGatewayConnectionState::Connected,
                errorCode == 1101
                    ? "Łączność IBKR odzyskana; ponawianie subskrypcji..."
                    : "Łączność IBKR odzyskana; zachowano subskrypcje.");
        }
        return;
    }
    if (errorCode == 2103 || errorCode == 2104 ||
        errorCode == 2105 || errorCode == 2106) {
        {
            const std::lock_guard<std::mutex> lock(statusMutex_);
            if (errorCode == 2103) {
                marketDataFarmAvailable_ = false;
            } else if (errorCode == 2104) {
                marketDataFarmAvailable_ = true;
            } else if (errorCode == 2105) {
                historicalDataFarmAvailable_ = false;
            } else {
                historicalDataFarmAvailable_ = true;
            }
        }
        ErrorLogger::warning(message);
        if (status().state == IBGatewayConnectionState::Connected) {
            updateStatus(
                IBGatewayConnectionState::Connected,
                "Zmiana stanu farmy danych IBKR: " + errorString);
        }
        return;
    }
    if (isInformationalError(errorCode)) {
        ErrorLogger::warning(message);
        return;
    }
    if (errorCode >= 2100 && errorCode <= 2199) {
        ErrorLogger::warning(message);
        return;
    }

    const IBGatewayConnectionStatus currentStatus = status();
    if (currentStatus.state == IBGatewayConnectionState::Connecting ||
        currentStatus.state == IBGatewayConnectionState::Error) {
        updateStatus(IBGatewayConnectionState::Error, message);
    } else if (currentStatus.state == IBGatewayConnectionState::Connected) {
        const IBKRInstrumentDefinition* instrument =
            findInstrumentByRequestId(id);
        const IBKRInstrumentDefinition* quoteInstrument =
            findInstrumentByQuoteRequestId(id);
        if (id == eurUsdHistoricalRequestId) {
            ErrorLogger::warning(message);
            updateCandleMessage(message);
        } else if (quoteInstrument != nullptr) {
            const std::string symbol = quoteInstrument->databaseSymbol;
            ErrorLogger::warning(
                "Błąd kwotowań IBKR dla " + symbol + ": " + message);
            if (id == eurUsdQuoteRequestId) {
                updateQuoteMessage(message);
            }
        } else if (instrument != nullptr) {
            std::string normalizedError = errorString;
            std::transform(
                normalizedError.begin(),
                normalizedError.end(),
                normalizedError.begin(),
                [](unsigned char character) {
                    return static_cast<char>(std::tolower(character));
                });
            const bool missingPermissions =
                instrument->pollHistoricalData &&
                errorCode == 162 &&
                (normalizedError.find("permission") != std::string::npos ||
                 normalizedError.find("not subscribed") !=
                     std::string::npos ||
                 normalizedError.find("subscription") !=
                     std::string::npos);
            if (missingPermissions) {
                const std::string symbol = instrument->databaseSymbol;
                {
                    const std::lock_guard<std::mutex> lock(statusMutex_);
                    instrumentsWithoutMarketDataPermissions_.insert(symbol);
                    historicalPollCandlesBySymbol_.erase(symbol);
                    pendingHistoricalPollRequestIdsBySymbol_.erase(symbol);
                    historicalPollDeadlineBySymbol_.erase(symbol);
                    historicalPollInProgressBySymbol_[symbol] = false;
                    nextHistoricalPollAtBySymbol_[symbol] =
                        std::chrono::steady_clock::time_point::max();
                }
                ErrorLogger::warning(
                    "Brak uprawnień do danych IBKR dla " + symbol +
                    "; zatrzymano automatyczne odpytywanie. Po nadaniu "
                    "uprawnień rozłącz i połącz Gateway ponownie. " + message);
            } else {
                ErrorLogger::warning(
                    "Błąd strumienia IBKR dla " +
                    std::string(instrument->databaseSymbol) + ": " + message);
            }
            if (instrument->pollHistoricalData && !missingPermissions) {
                finishHistoricalPollRequest(id);
            }
        } else {
            bool historyRequestFailed = false;
            {
                const std::lock_guard<std::mutex> lock(statusMutex_);
                historyRequestFailed =
                    historySyncInProgress_ &&
                    id == historySyncRequestId_;
            }
            if (historyRequestFailed) {
                skipCurrentHistoryInstrument(message);
            } else {
                ErrorLogger::warning(message);
            }
        }
    }
}

/**
 * Rozróżnia rozłączenie zainicjowane przez aplikację od utraty połączenia.
 */
void IBGatewayClient::connectionClosed() {
    if (tradingEngine_ != nullptr) {
        tradingEngine_->onDisconnected();
    }
    const bool requestedByApplication = stopRequested_.load();
    const bool historyWasInProgress = historySyncInProgress();
    if (historyWasInProgress) {
        failHistorySync("Połączenie z IB Gateway zostało przerwane.");
    }
    const IBGatewayConnectionStatus currentStatus = status();
    if (currentStatus.state == IBGatewayConnectionState::Error) {
        return;
    }
    if (!requestedByApplication &&
        currentStatus.state == IBGatewayConnectionState::Connecting) {
        updateStatus(
            IBGatewayConnectionState::Error,
            "IB Gateway zamknął połączenie przed zakończeniem "
            "uzgadniania API.");
        return;
    }
    updateStatus(
        IBGatewayConnectionState::Disconnected,
        requestedByApplication
            ? "Rozłączono."
            : "Połączenie z IB Gateway zostało przerwane.");
    if (!historyWasInProgress) {
        updateCandleMessage(
            requestedByApplication
                ? "Rozłączono strumień świec EUR/USD."
                : "Utracono połączenie; ostatnia odebrana świeca pozostaje widoczna.");
    }
    updateQuoteMessage(
        requestedByApplication
            ? "Rozłączono kwotowania EUR/USD."
            : "Utracono połączenie z kwotowaniami EUR/USD.");
}

/**
 * Zachowuje nową cenę bid albo ask i odświeża widok.
 */
void IBGatewayClient::tickPrice(
    int requestId,
    TickType tickType,
    double price,
    const TickAttrib& attrib) {
    static_cast<void>(attrib);
    if (tradingEngine_ != nullptr &&
        tradingEngine_->onTickPrice(requestId, tickType, price)) {
        return;
    }
    const IBKRInstrumentDefinition* instrument =
        findInstrumentByQuoteRequestId(requestId);
    const bool isBid = tickType == BID || tickType == DELAYED_BID;
    const bool isAsk = tickType == ASK || tickType == DELAYED_ASK;
    if (instrument == nullptr ||
        !std::isfinite(price) || price <= 0.0 || (!isBid && !isAsk)) {
        return;
    }
    const std::int64_t receivedAtUtcMs =
        std::chrono::duration_cast<std::chrono::milliseconds>(
            std::chrono::system_clock::now().time_since_epoch())
            .count();

    bool shouldNotify = false;
    {
        const std::lock_guard<std::mutex> lock(statusMutex_);
        IBGatewayQuoteSnapshot& quote =
            quotesBySymbol_[instrument->databaseSymbol];
        quote.delayed =
            tickType == DELAYED_BID || tickType == DELAYED_ASK;
        if (isBid) {
            quote.bid = price;
            quote.bidAvailable = true;
            quote.bidReceivedAtUtcMs = receivedAtUtcMs;
        } else {
            quote.ask = price;
            quote.askAvailable = true;
            quote.askReceivedAtUtcMs = receivedAtUtcMs;
        }
        const std::string symbol = instrument->databaseSymbol;
        quote.message = quote.delayed
            ? "Uwaga: kwotowania " + symbol + " są opóźnione."
            : "Bieżące kwotowania " + symbol + " z IBKR.";
        if (requestId == eurUsdQuoteRequestId) {
            quote_ = quote;
            shouldNotify = true;
        }
    }
    if (shouldNotify) {
        notifyStatusChanged();
    }
}

/**
 * Odbiera świece z początkowej historii lub bieżącej synchronizacji.
 */
void IBGatewayClient::historicalData(int requestId, const Bar& bar) {
    const IBKRInstrumentDefinition* liveInstrument =
        findInstrumentByRequestId(requestId);
    if (liveInstrument != nullptr) {
        if (liveInstrument->pollHistoricalData) {
            const HistoricalPollSeries series =
                historicalPollSeriesForRequestId(
                    *liveInstrument, requestId);
            if (series == HistoricalPollSeries::None) {
                return;
            }
            const std::string symbol = liveInstrument->databaseSymbol;
            {
                const std::lock_guard<std::mutex> lock(statusMutex_);
                const auto pending =
                    pendingHistoricalPollRequestIdsBySymbol_.find(symbol);
                if (pending ==
                        pendingHistoricalPollRequestIdsBySymbol_.end() ||
                    pending->second.count(requestId) == 0) {
                    return;
                }
            }

            std::int64_t timestampUtc = 0;
            if (!parseIbkrTimestamp(bar.time, timestampUtc)) {
                ErrorLogger::warning(
                    "IBKR zwróciło nieprawidłowy znacznik czasu świecy dla " +
                    symbol + ".");
                return;
            }

            const auto currentMinute = std::chrono::floor<
                std::chrono::minutes>(std::chrono::system_clock::now());
            const auto currentMinuteUtc = std::chrono::duration_cast<
                std::chrono::seconds>(currentMinute.time_since_epoch()).count();
            if (timestampUtc >= currentMinuteUtc) {
                return;
            }
            const bool validCandle =
                std::isfinite(bar.open) && std::isfinite(bar.high) &&
                std::isfinite(bar.low) && std::isfinite(bar.close) &&
                bar.high >= bar.open && bar.high >= bar.close &&
                bar.low <= bar.open && bar.low <= bar.close &&
                bar.low <= bar.high;
            const bool validQuote =
                std::isfinite(bar.close) && bar.close > 0.0;
            if ((series == HistoricalPollSeries::Candle && !validCandle) ||
                (series != HistoricalPollSeries::Candle && !validQuote)) {
                ErrorLogger::warning(
                    series == HistoricalPollSeries::Candle
                        ? "Pominięto świecę IBKR z nieprawidłowym OHLC dla " +
                              symbol + "."
                        : "Pominięto nieprawidłową cenę BID/ASK IBKR dla " +
                              symbol + ".");
                return;
            }

            IBKRCandleData candle;
            if (series == HistoricalPollSeries::Candle) {
                candle.symbol = symbol;
                candle.timestampUtc = timestampUtc;
                candle.open = bar.open;
                candle.high = bar.high;
                candle.low = bar.low;
                candle.close = bar.close;
                candle.volume = formatIbkrVolume(bar);
            }
            {
                const std::lock_guard<std::mutex> lock(statusMutex_);
                const auto pending =
                    pendingHistoricalPollRequestIdsBySymbol_.find(symbol);
                if (pending ==
                        pendingHistoricalPollRequestIdsBySymbol_.end() ||
                    pending->second.count(requestId) == 0) {
                    return;
                }
                HistoricalPollCandle& candleParts =
                    historicalPollCandlesBySymbol_[symbol][timestampUtc];
                if (series == HistoricalPollSeries::Candle) {
                    candleParts.candle = std::move(candle);
                    candleParts.candleAvailable = true;
                } else if (series == HistoricalPollSeries::Bid) {
                    candleParts.bid = bar.close;
                    candleParts.bidAvailable = true;
                } else {
                    candleParts.ask = bar.close;
                    candleParts.askAvailable = true;
                }
            }
            return;
        }
        if (requestId != eurUsdHistoricalRequestId) {
            return;
        }
        std::int64_t timestampUtc = 0;
        if (!parseIbkrTimestamp(bar.time, timestampUtc)) {
            ErrorLogger::warning(
                "IBKR zwróciło nieprawidłowy znacznik czasu "
                "świecy historycznej.");
            updateCandleMessage(
                "IBKR zwróciło nieprawidłowy czas świecy historycznej.");
            return;
        }

        const std::lock_guard<std::mutex> lock(statusMutex_);
        candle_.available = true;
        candle_.timestampUtc = timestampUtc;
        if (!formatLocalTimestamp(timestampUtc, candle_.timestamp)) {
            candle_.timestamp = "Nie można przeliczyć czasu świecy.";
        }
        candle_.open = bar.open;
        candle_.high = bar.high;
        candle_.low = bar.low;
        candle_.close = bar.close;
        return;
    }

    std::string symbol;
    bool backfill = false;
    std::int64_t cursorTimestampUtc = 0;
    std::int64_t chunkEndTimestampUtc = 0;
    std::int64_t backfillStartUtc = 0;
    {
        const std::lock_guard<std::mutex> lock(statusMutex_);
        if (!historySyncInProgress_ ||
            requestId != historySyncRequestId_) {
            return;
        }
        symbol = historySyncSymbol_;
        backfill = historySyncBackfill_;
        cursorTimestampUtc = historySyncCursorTimestampUtc_;
        chunkEndTimestampUtc = historySyncCurrentChunkEndUtc_;
        backfillStartUtc = historySyncBackfillStartUtc_;
    }

    std::int64_t timestampUtc = 0;
    if (!parseIbkrTimestamp(bar.time, timestampUtc)) {
        ErrorLogger::warning(
            "Pominięto świecę synchronizacji IBKR z nieprawidłowym czasem.");
        return;
    }
    const auto currentMinute = std::chrono::floor<std::chrono::minutes>(
        std::chrono::system_clock::now());
    const auto currentMinuteUtc = std::chrono::duration_cast<
        std::chrono::seconds>(currentMinute.time_since_epoch()).count();
    if (timestampUtc >= currentMinuteUtc) {
        return;
    }
    if (backfill) {
        if (timestampUtc < backfillStartUtc ||
            timestampUtc > chunkEndTimestampUtc) {
            return;
        }
    } else if (timestampUtc <= cursorTimestampUtc ||
               timestampUtc > chunkEndTimestampUtc) {
        return;
    }
    if (!std::isfinite(bar.open) || !std::isfinite(bar.high) ||
        !std::isfinite(bar.low) || !std::isfinite(bar.close) ||
        bar.high < bar.open || bar.high < bar.close ||
        bar.low > bar.open || bar.low > bar.close ||
        bar.low > bar.high) {
        ErrorLogger::warning(
            "Pominięto świecę synchronizacji IBKR z nieprawidłowym OHLC.");
        return;
    }

    IBKRCandleData candle;
    candle.symbol = std::move(symbol);
    candle.timestampUtc = timestampUtc;
    candle.open = bar.open;
    candle.high = bar.high;
    candle.low = bar.low;
    candle.close = bar.close;
    candle.volume = formatIbkrVolume(bar);
    {
        const std::lock_guard<std::mutex> lock(statusMutex_);
        if (historySyncInProgress_ &&
            requestId == historySyncRequestId_) {
            historySyncCandles_.push_back(std::move(candle));
        }
    }
}

/**
 * Pokazuje aktywną świecę i zapisuje poprzednią po rozpoczęciu kolejnej minuty.
 */
void IBGatewayClient::historicalDataUpdate(int requestId, const Bar& bar) {
    const IBKRInstrumentDefinition* instrument =
        findInstrumentByRequestId(requestId);
    if (instrument == nullptr || instrument->pollHistoricalData) {
        return;
    }
    const std::string symbol = instrument->databaseSymbol;

    std::int64_t timestampUtc = 0;
    if (!parseIbkrTimestamp(bar.time, timestampUtc)) {
        ErrorLogger::warning(
            "IBKR zwróciło nieprawidłowy znacznik czasu aktualnej świecy.");
        updateCandleMessage(
            "IBKR zwróciło nieprawidłowy czas aktualnej świecy.");
        return;
    }

    IBKRCandleData updatedCandle;
    updatedCandle.symbol = symbol;
    updatedCandle.timestampUtc = timestampUtc;
    updatedCandle.open = bar.open;
    updatedCandle.high = bar.high;
    updatedCandle.low = bar.low;
    updatedCandle.close = bar.close;
    updatedCandle.volume = formatIbkrVolume(bar);

    const bool isDisplayedInstrument =
        requestId == eurUsdHistoricalRequestId;

    const auto currentMinute = std::chrono::floor<std::chrono::minutes>(
        std::chrono::system_clock::now());
    const auto currentMinuteUtc = std::chrono::duration_cast<
        std::chrono::seconds>(currentMinute.time_since_epoch()).count();

    bool isOutOfOrderUpdate = false;
    bool shouldUpdateDisplay = false;
    {
        const std::lock_guard<std::mutex> lock(statusMutex_);
        const auto quote = quotesBySymbol_.find(symbol);
        if (quote != quotesBySymbol_.end()) {
            updatedCandle.bidAvailable = quote->second.bidAvailable;
            updatedCandle.bid = quote->second.bid;
            updatedCandle.askAvailable = quote->second.askAvailable;
            updatedCandle.ask = quote->second.ask;
        }
        const auto lastCompleted =
            lastCompletedCandleTimestampBySymbol_.find(symbol);
        const auto pending =
            pendingCandlesBySymbol_.find(symbol);
        if (lastCompleted != lastCompletedCandleTimestampBySymbol_.end() &&
            timestampUtc <= lastCompleted->second) {
            isOutOfOrderUpdate = true;
        } else if (pending != pendingCandlesBySymbol_.end() &&
                   timestampUtc < pending->second.timestampUtc) {
            isOutOfOrderUpdate = true;
        } else {
            if (pending != pendingCandlesBySymbol_.end() &&
                timestampUtc > pending->second.timestampUtc) {
                const std::int64_t completedTimestamp =
                    pending->second.timestampUtc;
                enqueueCompletedCandle(std::move(pending->second));
                lastCompletedCandleTimestampBySymbol_[symbol] =
                    completedTimestamp;
            }

            pendingCandlesBySymbol_[symbol] = std::move(updatedCandle);
            if (timestampUtc < currentMinuteUtc) {
                const auto closed = pendingCandlesBySymbol_.find(symbol);
                if (closed != pendingCandlesBySymbol_.end()) {
                    enqueueCompletedCandle(std::move(closed->second));
                    lastCompletedCandleTimestampBySymbol_[symbol] =
                        timestampUtc;
                    pendingCandlesBySymbol_.erase(closed);
                }
            }
            if (isDisplayedInstrument) {
                candle_.available = true;
                candle_.timestampUtc = timestampUtc;
                if (!formatLocalTimestamp(timestampUtc, candle_.timestamp)) {
                    candle_.timestamp = "Nie można przeliczyć czasu świecy.";
                }
                candle_.open = bar.open;
                candle_.high = bar.high;
                candle_.low = bar.low;
                candle_.close = bar.close;
                candle_.message =
                    "Aktualizacja świecy EUR/USD 1-minutowej z IBKR.";
                shouldUpdateDisplay = true;
            }
        }
    }

    if (isOutOfOrderUpdate) {
        ErrorLogger::warning(
            "IBKR zwróciło aktualizację świecy starszą niż bieżąca; "
            "pominięto ją.");
    } else if (shouldUpdateDisplay) {
        notifyStatusChanged();
    }
    persistNextCompletedCandle();
}

/**
 * Przenosi świece starsze od bieżącej minuty do kolejki zapisu.
 */
void IBGatewayClient::flushClosedPendingCandles() {
    const auto currentMinute = std::chrono::floor<std::chrono::minutes>(
        std::chrono::system_clock::now());
    const auto currentMinuteUtc = std::chrono::duration_cast<
        std::chrono::seconds>(currentMinute.time_since_epoch()).count();

    const std::lock_guard<std::mutex> lock(statusMutex_);
    for (auto pending = pendingCandlesBySymbol_.begin();
         pending != pendingCandlesBySymbol_.end();) {
        const std::int64_t timestampUtc = pending->second.timestampUtc;
        if (timestampUtc >= currentMinuteUtc) {
            ++pending;
            continue;
        }

        const auto lastCompleted =
            lastCompletedCandleTimestampBySymbol_.find(pending->first);
        if (lastCompleted == lastCompletedCandleTimestampBySymbol_.end() ||
            timestampUtc > lastCompleted->second) {
            enqueueCompletedCandle(std::move(pending->second));
            lastCompletedCandleTimestampBySymbol_[pending->first] =
                timestampUtc;
        }
        pending = pendingCandlesBySymbol_.erase(pending);
    }
}

/**
 * Kończy jedną serię pollera i zapisuje najnowszą świecę z pełnym BID/ASK.
 * @param requestId Identyfikator zakończonego żądania IBKR.
 */
void IBGatewayClient::finishHistoricalPollRequest(int requestId) {
    const IBKRInstrumentDefinition* instrument =
        findInstrumentByRequestId(requestId);
    if (instrument == nullptr || !instrument->pollHistoricalData) {
        return;
    }

    const std::string symbol = instrument->databaseSymbol;
    bool shouldSaveCandle = false;
    bool missingMatchingCandle = false;
    const bool requiresQuotes =
        instrument->bidHistoricalRequestId != 0 ||
        instrument->askHistoricalRequestId != 0;
    {
        const std::lock_guard<std::mutex> lock(statusMutex_);
        const auto pendingRequests =
            pendingHistoricalPollRequestIdsBySymbol_.find(symbol);
        if (pendingRequests ==
                pendingHistoricalPollRequestIdsBySymbol_.end() ||
            pendingRequests->second.erase(requestId) == 0 ||
            !pendingRequests->second.empty()) {
            return;
        }

        const auto candles = historicalPollCandlesBySymbol_.find(symbol);
        const HistoricalPollCandle* latestCompleteCandle = nullptr;
        std::int64_t latestTimestampUtc = 0;
        if (candles != historicalPollCandlesBySymbol_.end()) {
            for (const auto& [timestampUtc, candleParts] : candles->second) {
                if (!candleParts.candleAvailable ||
                    (requiresQuotes &&
                     (!candleParts.bidAvailable ||
                      !candleParts.askAvailable ||
                      !std::isfinite(candleParts.bid) ||
                      !std::isfinite(candleParts.ask) ||
                      candleParts.bid <= 0.0 ||
                      candleParts.ask < candleParts.bid)) ||
                    (latestCompleteCandle != nullptr &&
                     timestampUtc <= latestTimestampUtc)) {
                    continue;
                }
                latestCompleteCandle = &candleParts;
                latestTimestampUtc = timestampUtc;
            }
        }

        if (latestCompleteCandle != nullptr) {
            IBKRCandleData candle = latestCompleteCandle->candle;
            if (requiresQuotes) {
                candle.bidAvailable = true;
                candle.bid = latestCompleteCandle->bid;
                candle.askAvailable = true;
                candle.ask = latestCompleteCandle->ask;
            }

            const auto lastCompleted =
                lastCompletedCandleTimestampBySymbol_.find(symbol);
            if (lastCompleted == lastCompletedCandleTimestampBySymbol_.end() ||
                candle.timestampUtc > lastCompleted->second) {
                enqueueCompletedCandle(std::move(candle));
                lastCompletedCandleTimestampBySymbol_[symbol] =
                    latestCompleteCandle->candle.timestampUtc;
                shouldSaveCandle = true;
            }
        } else {
            missingMatchingCandle = true;
        }

        historicalPollCandlesBySymbol_.erase(symbol);
        pendingHistoricalPollRequestIdsBySymbol_.erase(pendingRequests);
        historicalPollDeadlineBySymbol_.erase(symbol);
        historicalPollInProgressBySymbol_[symbol] = false;
        nextHistoricalPollAtBySymbol_[symbol] =
            std::chrono::steady_clock::now() +
            delayedHistoricalPollInterval;
    }

    if (missingMatchingCandle) {
        ErrorLogger::warning(
            requiresQuotes
                ? "IBKR nie zwróciło wspólnej świecy OHLC, BID i ASK dla " +
                      symbol + "; pominięto zapis tej serii."
                : "IBKR nie zwróciło świecy OHLC dla " + symbol +
                      "; pominięto zapis tej serii.");
    }
    if (shouldSaveCandle) {
        persistNextCompletedCandle();
    }
}

/**
 * Kończy początkowy odczyt lub zapis historii synchronizacyjnej.
 */
void IBGatewayClient::historicalDataEnd(
    int requestId,
    const std::string& startDateStr,
    const std::string& endDateStr) {
    static_cast<void>(startDateStr);
    static_cast<void>(endDateStr);

    const IBKRInstrumentDefinition* pollInstrument =
        findInstrumentByRequestId(requestId);
    if (pollInstrument != nullptr && pollInstrument->pollHistoricalData) {
        finishHistoricalPollRequest(requestId);
        return;
    }

    std::vector<IBKRCandleData> synchronizedCandles;
    std::size_t instrumentIndex = 0;
    std::int64_t currentChunkEndUtc = 0;
    std::int64_t targetTimestampUtc = 0;
    bool isBackfill = false;
    bool continueBackfill = false;
    bool isHistorySyncRequest = false;
    {
        const std::lock_guard<std::mutex> lock(statusMutex_);
        if (historySyncInProgress_ &&
            requestId == historySyncRequestId_) {
            isHistorySyncRequest = true;
            instrumentIndex = historySyncInstrumentIndex_;
            currentChunkEndUtc = historySyncCurrentChunkEndUtc_;
            targetTimestampUtc = historySyncTargetTimestampUtc_;
            isBackfill = historySyncBackfill_;
            historySyncRequestId_ = 0;
            historySyncDeadline_ = {};
            if (isBackfill &&
                historySyncCandles_.size() <
                    maximumHistoryCandlesPerInstrument &&
                currentChunkEndUtc - secondsPerDay >
                    historySyncBackfillStartUtc_) {
                historySyncCurrentChunkEndUtc_ =
                    currentChunkEndUtc - secondsPerDay;
                historySyncRequested_ = true;
                candle_.message =
                    "Pobieranie wcześniejszego fragmentu historii " +
                    historySyncSymbol_ + " (zakres 1 dzień).";
                continueBackfill = true;
            } else {
                synchronizedCandles.swap(historySyncCandles_);
            }
        }
    }

    if (isHistorySyncRequest) {
        if (continueBackfill) {
            notifyStatusChanged();
            return;
        }

        std::sort(
            synchronizedCandles.begin(),
            synchronizedCandles.end(),
            [](const IBKRCandleData& first, const IBKRCandleData& second) {
                return first.timestampUtc < second.timestampUtc;
            });
        synchronizedCandles.erase(
            std::unique(
                synchronizedCandles.begin(),
                synchronizedCandles.end(),
                [](const IBKRCandleData& first, const IBKRCandleData& second) {
                    return first.symbol == second.symbol &&
                           first.timestampUtc == second.timestampUtc;
                }),
            synchronizedCandles.end());
        if (isBackfill &&
            synchronizedCandles.size() > maximumHistoryCandlesPerInstrument) {
            synchronizedCandles.erase(
                synchronizedCandles.begin(),
                synchronizedCandles.end() -
                    maximumHistoryCandlesPerInstrument);
        }

        std::size_t savedCandleCount = 0;
        std::string saveError;
        for (std::size_t firstIndex = 0;
             firstIndex < synchronizedCandles.size();
             firstIndex += maximumHistoryCandlesPerInstrument) {
            const std::size_t lastIndex = std::min(
                firstIndex + maximumHistoryCandlesPerInstrument,
                synchronizedCandles.size());
            const std::vector<IBKRCandleData> candleBatch(
                synchronizedCandles.begin() +
                    static_cast<std::ptrdiff_t>(firstIndex),
                synchronizedCandles.begin() +
                    static_cast<std::ptrdiff_t>(lastIndex));
            std::size_t batchSavedCount = 0;
            if (!CandleHistoryClient::saveIbkrCandles(
                    candleBatch, batchSavedCount, saveError)) {
                failHistorySync(saveError);
                return;
            }
            savedCandleCount += batchSavedCount;
        }

        bool moreInstrumentsRemain = false;
        {
            const std::lock_guard<std::mutex> lock(statusMutex_);
            if (!historySyncInProgress_) {
                return;
            }
            historySyncSavedCandleCount_ += savedCandleCount;
            if (!isBackfill &&
                currentChunkEndUtc < targetTimestampUtc) {
                historySyncCursorTimestampUtc_ = currentChunkEndUtc;
                historySyncCurrentChunkEndUtc_ = std::min(
                    currentChunkEndUtc + secondsPerDay,
                    targetTimestampUtc);
                historySyncRequested_ = true;
                historySyncCandles_.clear();
                candle_.message =
                    "Zapisano fragment historii " + historySyncSymbol_ +
                    "; pobieranie kolejnego zakresu 1-dniowego.";
            } else {
                ++historySyncInstrumentIndex_;
                historySyncInstrumentPrepared_ = false;
                historySyncCursorTimestampUtc_ = 0;
                historySyncCurrentChunkEndUtc_ = 0;
                historySyncTargetTimestampUtc_ = 0;
                historySyncBackfillStartUtc_ = 0;
                historySyncBackfill_ = false;
                historySyncSymbol_.clear();
                historySyncCandles_.clear();
                moreInstrumentsRemain =
                    historySyncInstrumentIndex_ <
                    ibkrInstrumentRegistry.size();
                if (moreInstrumentsRemain) {
                    historySyncRequested_ = true;
                    candle_.message =
                        "Zapisano historię " +
                        std::string(
                            ibkrInstrumentRegistry[instrumentIndex]
                                .databaseSymbol) +
                        "; pobieranie kolejnego instrumentu.";
                } else {
                    historySyncInProgress_ = false;
                    historySyncRequested_ = false;
                    candle_.message =
                        "Synchronizacja historii IBKR zakończona. Zapisano " +
                        std::to_string(historySyncSavedCandleCount_) +
                        " świec.";
                    if (historySyncSkippedInstrumentCount_ > 0) {
                        candle_.message +=
                            " Pominięto instrumentów: " +
                            std::to_string(historySyncSkippedInstrumentCount_) +
                            ".";
                    }
                }
            }
        }
        notifyStatusChanged();
        return;
    }

    if (requestId != eurUsdHistoricalRequestId) {
        return;
    }

    {
        const std::lock_guard<std::mutex> lock(statusMutex_);
        candle_.message = candle_.available
            ? "Ostatnia świeca EUR/USD 1-minutowa z IBKR."
            : "IBKR nie zwróciło świecy EUR/USD dla ostatnich 30 minut.";
    }
    notifyStatusChanged();
}

/**
 * Łączy socket, odbiera komunikaty API i zawsze zamyka zasoby po zakończeniu.
 */
void IBGatewayClient::runConnection(
    std::string host, int port, int clientId) {
    constexpr std::size_t maximumReconnectAttempts = 10;
    std::size_t reconnectAttempt = 0;

    while (!stopRequested_.load()) {
        runConnectionAttempt(host, port, clientId);
        if (stopRequested_.load() ||
            !connectionWasEstablished_.load()) {
            return;
        }

        bool connectionWasStable = false;
        {
            const std::lock_guard<std::mutex> lock(statusMutex_);
            if (connectionEstablishedAt_ !=
                    std::chrono::steady_clock::time_point{} &&
                std::chrono::steady_clock::now() -
                        connectionEstablishedAt_ >=
                    std::chrono::minutes(5)) {
                connectionEstablishedAt_ = {};
                connectionWasStable = true;
            }
        }
        if (connectionWasStable) {
            reconnectAttempt = 0;
        }

        const IBGatewayConnectionStatus finalStatus = status();
        if (finalStatus.state != IBGatewayConnectionState::Disconnected &&
            finalStatus.state != IBGatewayConnectionState::Error) {
            return;
        }
        if (reconnectAttempt >= maximumReconnectAttempts) {
            updateStatus(
                IBGatewayConnectionState::Error,
                "Wykorzystano 10 prób automatycznego połączenia z IB Gateway; "
                "wymagane jest ponowne połączenie ręczne.");
            return;
        }

        ++reconnectAttempt;
        const std::size_t exponent =
            std::min<std::size_t>(reconnectAttempt - 1, 6);
        const auto delay = std::chrono::seconds(
            std::min<std::size_t>(1ULL << exponent, 60));
        updateStatus(
            IBGatewayConnectionState::Connecting,
            "Utracono połączenie z IB Gateway; ponowienie " +
                std::to_string(reconnectAttempt) + "/10 za " +
                std::to_string(delay.count()) + " s.");
        ErrorLogger::warning(
            "Automatyczne ponowienie połączenia IBKR " +
            std::to_string(reconnectAttempt) + "/10 po " +
            std::to_string(delay.count()) + " sekundach.");

        const auto retryAt = std::chrono::steady_clock::now() + delay;
        while (!stopRequested_.load() &&
               std::chrono::steady_clock::now() < retryAt) {
            readerSignal_.waitForSignal();
        }
    }
}

/**
 * Łączy socket, odbiera komunikaty API i zawsze zamyka zasoby po zakończeniu.
 */
void IBGatewayClient::runConnectionAttempt(
    std::string host, int port, int clientId) {
    std::unique_ptr<EClientSocket> client;
    bool disconnected = false;
    std::array<bool, ibkrInstrumentRegistry.size()> historicalRequestsStarted{};
    std::array<bool, ibkrInstrumentRegistry.size()> quoteRequestsStarted{};
    std::array<std::string, ibkrInstrumentRegistry.size()>
        activeContractMonths{};
    if (connectionWasEstablished_.load()) {
        const std::lock_guard<std::mutex> lock(statusMutex_);
        pendingCandlesBySymbol_.clear();
        quotesBySymbol_.clear();
        historicalPollCandlesBySymbol_.clear();
        pendingHistoricalPollRequestIdsBySymbol_.clear();
        historicalPollInProgressBySymbol_.clear();
        historicalPollDeadlineBySymbol_.clear();
        nextHistoricalPollAtBySymbol_.clear();
        marketConnectivityAvailable_ = true;
        marketDataFarmAvailable_ = true;
        historicalDataFarmAvailable_ = true;
        subscriptionsNeedResubscription_ = false;
        quote_ = {};
        quote_.message =
            "Oczekiwanie na kwotowania bid/ask po ponownym połączeniu.";
    }
    try {
        std::deque<std::chrono::steady_clock::time_point>
            historicalRequestTimes;
        std::chrono::steady_clock::time_point lastHistoricalRequestGroupAt{};
        const auto reserveHistoricalRequests =
            [&historicalRequestTimes,
             &lastHistoricalRequestGroupAt](std::size_t requestCount) {
                const auto now = std::chrono::steady_clock::now();
                while (!historicalRequestTimes.empty() &&
                       now - historicalRequestTimes.front() >=
                           historicalPacingWindow) {
                    historicalRequestTimes.pop_front();
                }
                if (requestCount >
                    maximumHistoricalRequestsPerWindow -
                        historicalRequestTimes.size()) {
                    return false;
                }
                if (requestCount > 0 &&
                    lastHistoricalRequestGroupAt !=
                        std::chrono::steady_clock::time_point{} &&
                    now - lastHistoricalRequestGroupAt <
                        historicalRequestGroupSpacing) {
                    return false;
                }
                for (std::size_t index = 0; index < requestCount; ++index) {
                    historicalRequestTimes.push_back(now);
                }
                if (requestCount > 0) {
                    lastHistoricalRequestGroupAt = now;
                }
                return true;
            };
        client = std::make_unique<EClientSocket>(this, &readerSignal_);
        client->asyncEConnect(true);
        if (!client->eConnect(host.c_str(), port, clientId)) {
            if (!stopRequested_.load() &&
                status().state == IBGatewayConnectionState::Connecting) {
                updateStatus(
                    IBGatewayConnectionState::Error,
                    "Nie udało się otworzyć połączenia. Sprawdź, czy "
                    "IB Gateway działa, API socket jest włączony i port "
                    "jest poprawny.");
            }
        } else {
            EReader reader(client.get(), &readerSignal_);
            reader.start();
            const auto handshakeDeadline =
                std::chrono::steady_clock::now() +
                connectionHandshakeTimeout;
            bool startApiSent = false;
            // Sesja zleceń startuje raz po uzgodnieniu połączenia.
            bool tradingSessionStarted = false;
            while (!stopRequested_.load()) {
                const IBGatewayConnectionStatus currentStatus = status();
                if (currentStatus.state == IBGatewayConnectionState::Error ||
                    currentStatus.state ==
                        IBGatewayConnectionState::Disconnecting) {
                    break;
                }
                bool shouldResubscribe = false;
                bool marketConnectivityAvailable = false;
                bool marketDataFarmAvailable = false;
                bool historicalDataFarmAvailable = false;
                {
                    const std::lock_guard<std::mutex> lock(statusMutex_);
                    shouldResubscribe = subscriptionsNeedResubscription_;
                    subscriptionsNeedResubscription_ = false;
                    marketConnectivityAvailable =
                        marketConnectivityAvailable_;
                    marketDataFarmAvailable = marketDataFarmAvailable_;
                    historicalDataFarmAvailable =
                        historicalDataFarmAvailable_;
                }
                if (shouldResubscribe) {
                    int activeHistorySyncRequestId = 0;
                    {
                        const std::lock_guard<std::mutex> lock(statusMutex_);
                        if (historySyncRequestId_ > 0) {
                            activeHistorySyncRequestId =
                                historySyncRequestId_;
                        }
                    }
                    if (client->isConnected() &&
                        activeHistorySyncRequestId != 0) {
                        client->cancelHistoricalData(
                            activeHistorySyncRequestId);
                    }
                    for (std::size_t index = 0;
                         index < ibkrInstrumentRegistry.size();
                         ++index) {
                        const IBKRInstrumentDefinition& instrument =
                            ibkrInstrumentRegistry[index];
                        if (client->isConnected() &&
                            historicalRequestsStarted[index] &&
                            instrument.historicalRequestId != 0) {
                            client->cancelHistoricalData(
                                instrument.historicalRequestId);
                            historicalRequestsStarted[index] = false;
                        }
                        if (instrument.pollHistoricalData) {
                            for (const int requestId :
                                 historicalPollRequestIds(instrument)) {
                                if (client->isConnected() && requestId != 0) {
                                    client->cancelHistoricalData(requestId);
                                }
                            }
                        }
                        if (client->isConnected() &&
                            quoteRequestsStarted[index] &&
                            instrument.quoteRequestId != 0) {
                            client->cancelMktData(instrument.quoteRequestId);
                            quoteRequestsStarted[index] = false;
                        }
                    }
                    {
                        const std::lock_guard<std::mutex> lock(statusMutex_);
                        historicalPollCandlesBySymbol_.clear();
                        pendingHistoricalPollRequestIdsBySymbol_.clear();
                        historicalPollInProgressBySymbol_.clear();
                        historicalPollDeadlineBySymbol_.clear();
                        if (historySyncInProgress_) {
                            historySyncRequestId_ = 0;
                            historySyncDeadline_ = {};
                            historySyncRequested_ = true;
                        }
                        for (const IBKRInstrumentDefinition& instrument :
                             ibkrInstrumentRegistry) {
                            if (instrument.pollHistoricalData) {
                                nextHistoricalPollAtBySymbol_[
                                    instrument.databaseSymbol] =
                                    std::chrono::steady_clock::now();
                            }
                        }
                    }
                }
                if (!client->isConnected()) {
                    if (currentStatus.state ==
                        IBGatewayConnectionState::Connecting) {
                        updateStatus(
                            IBGatewayConnectionState::Error,
                            "IB Gateway zamknął połączenie przed "
                            "zakończeniem logowania API.");
                    } else if (currentStatus.state ==
                               IBGatewayConnectionState::Connected) {
                        updateStatus(
                            IBGatewayConnectionState::Disconnected,
                            "Połączenie z IB Gateway zostało przerwane.");
                    }
                    break;
                }
                if (!startApiSent && client->EClient::serverVersion() > 0) {
                    client->startApi();
                    startApiSent = true;
                }
                if (currentStatus.state ==
                        IBGatewayConnectionState::Connected &&
                    marketConnectivityAvailable) {
                    const auto currentTime =
                        std::chrono::steady_clock::now();
                    std::unordered_set<std::string>
                        permissionBlockedSymbols;
                    {
                        const std::lock_guard<std::mutex> lock(statusMutex_);
                        permissionBlockedSymbols =
                            instrumentsWithoutMarketDataPermissions_;
                    }
                    for (const IBKRInstrumentDefinition& instrument :
                         ibkrInstrumentRegistry) {
                        if (!instrument.pollHistoricalData ||
                            permissionBlockedSymbols.count(
                                instrument.databaseSymbol) != 0) {
                            continue;
                        }
                        bool pollTimedOut = false;
                        {
                            const std::lock_guard<std::mutex> lock(
                                statusMutex_);
                            const auto deadline =
                                historicalPollDeadlineBySymbol_.find(
                                    instrument.databaseSymbol);
                            const auto inProgress =
                                historicalPollInProgressBySymbol_.find(
                                    instrument.databaseSymbol);
                            if (deadline !=
                                    historicalPollDeadlineBySymbol_.end() &&
                                inProgress !=
                                    historicalPollInProgressBySymbol_.end() &&
                                inProgress->second &&
                                currentTime >= deadline->second) {
                                historicalPollDeadlineBySymbol_.erase(
                                    deadline);
                                historicalPollInProgressBySymbol_[
                                    instrument.databaseSymbol] = false;
                                historicalPollCandlesBySymbol_.erase(
                                    instrument.databaseSymbol);
                                pendingHistoricalPollRequestIdsBySymbol_.erase(
                                    instrument.databaseSymbol);
                                nextHistoricalPollAtBySymbol_[
                                    instrument.databaseSymbol] =
                                    currentTime + delayedHistoricalPollInterval;
                                pollTimedOut = true;
                            }
                        }
                        if (!pollTimedOut) {
                            continue;
                        }
                        for (const int requestId :
                             historicalPollRequestIds(instrument)) {
                            if (requestId != 0) {
                                client->cancelHistoricalData(requestId);
                            }
                        }
                        ErrorLogger::warning(
                            "Przekroczono limit 45 sekund na odpowiedź "
                            "pollera IBKR dla " +
                            std::string(instrument.databaseSymbol) +
                            "; żądanie anulowano i zostanie ponowione.");
                    }

                    int timedOutHistorySyncRequestId = 0;
                    {
                        const std::lock_guard<std::mutex> lock(statusMutex_);
                        if (historySyncInProgress_ &&
                            historySyncRequestId_ > 0 &&
                            historySyncDeadline_ !=
                                std::chrono::steady_clock::time_point{} &&
                            currentTime >= historySyncDeadline_) {
                            timedOutHistorySyncRequestId =
                                historySyncRequestId_;
                            historySyncDeadline_ = {};
                        }
                    }
                    if (timedOutHistorySyncRequestId != 0) {
                        client->cancelHistoricalData(
                            timedOutHistorySyncRequestId);
                        skipCurrentHistoryInstrument(
                            "IBKR nie odpowiedziało na żądanie historii "
                            "w ciągu 60 sekund.");
                    }

                    for (std::size_t index = 0;
                         index < ibkrInstrumentRegistry.size();
                         ++index) {
                        const IBKRInstrumentDefinition& instrument =
                            ibkrInstrumentRegistry[index];
                        const std::string desiredContractMonth =
                            instrument.rollQuarterly
                            ? activeQuarterlyFutureContractMonth(
                                  std::chrono::system_clock::now())
                            : "";
                        if (desiredContractMonth !=
                            activeContractMonths[index]) {
                            bool historySyncForInstrument = false;
                            if (!activeContractMonths[index].empty()) {
                                const std::lock_guard<std::mutex> lock(
                                    statusMutex_);
                                historySyncForInstrument =
                                    historySyncInProgress_ &&
                                    historySyncInstrumentIndex_ == index;
                            }
                            if (historySyncForInstrument) {
                                continue;
                            }
                            if (instrument.pollHistoricalData) {
                                bool pollInProgress = false;
                                {
                                    const std::lock_guard<std::mutex> lock(
                                        statusMutex_);
                                    const auto requestInProgress =
                                        historicalPollInProgressBySymbol_.find(
                                            instrument.databaseSymbol);
                                    pollInProgress =
                                        requestInProgress !=
                                            historicalPollInProgressBySymbol_
                                                .end() &&
                                        requestInProgress->second;
                                    historicalPollInProgressBySymbol_[
                                        instrument.databaseSymbol] = false;
                                    historicalPollDeadlineBySymbol_.erase(
                                        instrument.databaseSymbol);
                                    historicalPollCandlesBySymbol_.erase(
                                        instrument.databaseSymbol);
                                    pendingHistoricalPollRequestIdsBySymbol_
                                        .erase(instrument.databaseSymbol);
                                    nextHistoricalPollAtBySymbol_[
                                        instrument.databaseSymbol] =
                                        std::chrono::steady_clock::now();
                                }
                                if (pollInProgress) {
                                    for (const int requestId :
                                         historicalPollRequestIds(instrument)) {
                                        if (requestId != 0) {
                                            client->cancelHistoricalData(
                                                requestId);
                                        }
                                    }
                                }
                            }
                            if (historicalRequestsStarted[index]) {
                                client->cancelHistoricalData(
                                    instrument.historicalRequestId);
                                historicalRequestsStarted[index] = false;
                            }
                            if (quoteRequestsStarted[index]) {
                                client->cancelMktData(
                                    instrument.quoteRequestId);
                                quoteRequestsStarted[index] = false;
                            }
                            if (!activeContractMonths[index].empty()) {
                                const std::lock_guard<std::mutex> lock(
                                    statusMutex_);
                                pendingCandlesBySymbol_.erase(
                                    instrument.databaseSymbol);
                                quotesBySymbol_.erase(
                                    instrument.databaseSymbol);
                            }
                            activeContractMonths[index] =
                                desiredContractMonth;
                        }
                        Contract contract;
                        configureContract(
                            contract, instrument, activeContractMonths[index]);
                        bool historySyncForInstrument = false;
                        {
                            const std::lock_guard<std::mutex> lock(
                                statusMutex_);
                            historySyncForInstrument =
                                historySyncInProgress_ &&
                                historySyncInstrumentIndex_ == index;
                        }
                        if (historySyncForInstrument) {
                            continue;
                        }
                        if (instrument.pollHistoricalData &&
                            permissionBlockedSymbols.count(
                                instrument.databaseSymbol) != 0) {
                            continue;
                        }
                        if (!historicalDataFarmAvailable) {
                            continue;
                        }
                        if (instrument.pollHistoricalData) {
                            bool shouldPoll = false;
                            {
                                const std::lock_guard<std::mutex> lock(
                                    statusMutex_);
                                const auto requestInProgress =
                                    historicalPollInProgressBySymbol_.find(
                                        instrument.databaseSymbol);
                                const auto nextPoll =
                                    nextHistoricalPollAtBySymbol_.find(
                                        instrument.databaseSymbol);
                                if ((requestInProgress ==
                                         historicalPollInProgressBySymbol_
                                             .end() ||
                                     !requestInProgress->second) &&
                                    (nextPoll ==
                                         nextHistoricalPollAtBySymbol_.end() ||
                                     currentTime >=
                                         nextPoll->second)) {
                                    std::size_t requestCount = 0;
                                    for (const int requestId :
                                         historicalPollRequestIds(instrument)) {
                                        if (requestId != 0) {
                                            ++requestCount;
                                        }
                                    }
                                    if (reserveHistoricalRequests(
                                            requestCount)) {
                                        historicalPollInProgressBySymbol_[
                                            instrument.databaseSymbol] = true;
                                        historicalPollDeadlineBySymbol_[
                                            instrument.databaseSymbol] =
                                            currentTime +
                                            historicalPollResponseTimeout;
                                        historicalPollCandlesBySymbol_.erase(
                                            instrument.databaseSymbol);
                                        std::unordered_set<int>& pendingRequests =
                                            pendingHistoricalPollRequestIdsBySymbol_[
                                                instrument.databaseSymbol];
                                        pendingRequests.clear();
                                        for (const int requestId :
                                             historicalPollRequestIds(
                                                 instrument)) {
                                            if (requestId != 0) {
                                                pendingRequests.insert(
                                                    requestId);
                                            }
                                        }
                                        shouldPoll = true;
                                    }
                                }
                            }
                            if (!shouldPoll) {
                                continue;
                            }
                            client->reqMarketDataType(
                                instrument.marketDataType);
                            const auto requestHistoricalSeries =
                                [&](int requestId, const char* dataType) {
                                    client->reqHistoricalData(
                                        requestId,
                                        contract,
                                        "",
                                        "1800 S",
                                        "1 min",
                                        dataType,
                                        instrument.useRegularTradingHours
                                            ? 1
                                            : 0,
                                        2,
                                        false,
                                        TagValueListSPtr());
                                };
                            if (instrument.historicalRequestId != 0) {
                                requestHistoricalSeries(
                                    instrument.historicalRequestId,
                                    instrument.whatToShow);
                            }
                            if (instrument.bidHistoricalRequestId != 0) {
                                requestHistoricalSeries(
                                    instrument.bidHistoricalRequestId, "BID");
                            }
                            if (instrument.askHistoricalRequestId != 0) {
                                requestHistoricalSeries(
                                    instrument.askHistoricalRequestId, "ASK");
                            }
                            continue;
                        }
                        if (historicalRequestsStarted[index]) {
                            continue;
                        }
                        if (!reserveHistoricalRequests(1)) {
                            continue;
                        }
                        if (instrument.historicalRequestId ==
                            eurUsdHistoricalRequestId) {
                            updateCandleMessage(
                                "Pobieranie świec EUR/USD "
                                "1-minutowych z IBKR...");
                        }
                        client->reqMarketDataType(
                            instrument.marketDataType);
                        client->reqHistoricalData(
                            instrument.historicalRequestId,
                            contract,
                            "",
                            "1800 S",
                            "1 min",
                            instrument.whatToShow,
                            instrument.useRegularTradingHours ? 1 : 0,
                            2,
                            true,
                            TagValueListSPtr());
                        historicalRequestsStarted[index] = true;
                    }
                }
                if (currentStatus.state ==
                        IBGatewayConnectionState::Connected &&
                    marketConnectivityAvailable &&
                    marketDataFarmAvailable) {
                    for (std::size_t index = 0;
                         index < ibkrInstrumentRegistry.size();
                         ++index) {
                        const IBKRInstrumentDefinition& instrument =
                            ibkrInstrumentRegistry[index];
                        if (instrument.quoteRequestId == 0 ||
                            quoteRequestsStarted[index]) {
                            continue;
                        }

                        Contract contract;
                        configureContract(
                            contract, instrument, activeContractMonths[index]);
                        if (instrument.quoteRequestId ==
                            eurUsdQuoteRequestId) {
                            updateQuoteMessage(
                                "Oczekiwanie na kwotowania bid/ask z IBKR...");
                        }
                        client->reqMarketDataType(
                            instrument.marketDataType);
                        client->reqMktData(
                            instrument.quoteRequestId,
                            contract,
                            "",
                            false,
                            false,
                            TagValueListSPtr());
                        quoteRequestsStarted[index] = true;
                    }
                }
                int historyRequestId = 0;
                std::size_t historyInstrumentIndex = 0;
                bool prepareHistoryInstrument = false;
                std::string historySymbol;
                std::int64_t historyChunkEndUtc = 0;
                {
                    const std::lock_guard<std::mutex> lock(statusMutex_);
                    if (historySyncRequested_ &&
                        historySyncInProgress_ &&
                        historicalDataFarmAvailable &&
                        historySyncInstrumentIndex_ <
                            ibkrInstrumentRegistry.size() &&
                        currentStatus.state ==
                            IBGatewayConnectionState::Connected &&
                        reserveHistoricalRequests(1)) {
                        historySyncRequested_ = false;
                        historyInstrumentIndex =
                            historySyncInstrumentIndex_;
                        historySyncDeadline_ =
                            std::chrono::steady_clock::now() +
                            historySyncResponseTimeout;
                        if (!historySyncInstrumentPrepared_) {
                            historySymbol =
                                ibkrInstrumentRegistry[
                                    historyInstrumentIndex].databaseSymbol;
                            historySyncSymbol_ = historySymbol;
                            historySyncRequestId_ = -1;
                            prepareHistoryInstrument = true;
                        } else {
                            historyRequestId = nextHistorySyncRequestId_++;
                            historySyncRequestId_ = historyRequestId;
                            historyChunkEndUtc =
                                historySyncCurrentChunkEndUtc_;
                        }
                    }
                }
                if (prepareHistoryInstrument) {
                    const IBKRInstrumentDefinition& instrument =
                        ibkrInstrumentRegistry[historyInstrumentIndex];
                    if (instrument.pollHistoricalData) {
                        for (const int requestId :
                             historicalPollRequestIds(instrument)) {
                            if (requestId != 0 && client->isConnected()) {
                                client->cancelHistoricalData(requestId);
                            }
                        }
                        const std::lock_guard<std::mutex> lock(statusMutex_);
                        historicalPollInProgressBySymbol_[
                            instrument.databaseSymbol] = false;
                        historicalPollDeadlineBySymbol_.erase(
                            instrument.databaseSymbol);
                        historicalPollCandlesBySymbol_.erase(
                            instrument.databaseSymbol);
                        pendingHistoricalPollRequestIdsBySymbol_.erase(
                            instrument.databaseSymbol);
                        nextHistoricalPollAtBySymbol_[
                            instrument.databaseSymbol] =
                            std::chrono::steady_clock::now() +
                            delayedHistoricalPollInterval;
                    }
                    const auto currentMinute =
                        std::chrono::floor<std::chrono::minutes>(
                            std::chrono::system_clock::now());
                    const std::int64_t targetTimestampUtc =
                        std::chrono::duration_cast<std::chrono::seconds>(
                            currentMinute.time_since_epoch()).count() -
                        60;
                    {
                        const std::lock_guard<std::mutex> lock(statusMutex_);
                        if (stopRequested_.load() ||
                            !historySyncInProgress_ ||
                            historySyncInstrumentIndex_ !=
                                historyInstrumentIndex ||
                            historySyncRequestId_ != -1) {
                            if (historySyncRequestId_ == -1) {
                                historySyncRequestId_ = 0;
                                historySyncDeadline_ = {};
                            }
                            continue;
                        }
                        historySyncTargetTimestampUtc_ = targetTimestampUtc;
                        historySyncBackfill_ = true;
                        historySyncBackfillStartUtc_ =
                            targetTimestampUtc - historySyncLookbackSeconds;
                        historySyncCursorTimestampUtc_ =
                            historySyncBackfillStartUtc_ - 60;
                        historySyncCurrentChunkEndUtc_ = targetTimestampUtc;
                        historySyncCandles_.clear();
                        historySyncInstrumentPrepared_ = true;
                        historySyncRequestId_ =
                            nextHistorySyncRequestId_++;
                        historyRequestId = historySyncRequestId_;
                        historyChunkEndUtc = historySyncCurrentChunkEndUtc_;
                        historySyncDeadline_ =
                            std::chrono::steady_clock::now() +
                            historySyncResponseTimeout;
                    }
                }
                if (historyRequestId != 0) {
                    if (stopRequested_.load() || !client->isConnected()) {
                        continue;
                    }
                    const IBKRInstrumentDefinition& instrument =
                        ibkrInstrumentRegistry[historyInstrumentIndex];
                    Contract contract;
                    std::string endDateTime;
                    if (!formatIbkrEndDateTime(
                            historyChunkEndUtc, endDateTime)) {
                        skipCurrentHistoryInstrument(
                            "Nie można sformatować końca zakresu historii.");
                        continue;
                    }
                    configureContract(
                        contract,
                        instrument,
                        activeContractMonths[historyInstrumentIndex]);
                    updateCandleMessage(
                        "Pobieranie historii " +
                        std::string(instrument.databaseSymbol) +
                        " w bezpiecznym fragmencie 1-dniowym...");
                    client->reqMarketDataType(
                        instrument.marketDataType);
                    client->reqHistoricalData(
                        historyRequestId,
                        contract,
                        endDateTime,
                        "1 D",
                        "1 min",
                        instrument.whatToShow,
                        instrument.useRegularTradingHours ? 1 : 0,
                        2,
                        false,
                        TagValueListSPtr());
                }
                if (currentStatus.state ==
                    IBGatewayConnectionState::Connected) {
                    if (tradingEngine_ != nullptr) {
                        if (!tradingSessionStarted) {
                            tradingEngine_->onConnected(*client);
                            tradingSessionStarted = true;
                        }
                        tradingEngine_->pump(*client);
                    }
                    flushClosedPendingCandles();
                    persistNextCompletedCandle();
                }
                if (currentStatus.state ==
                        IBGatewayConnectionState::Connecting &&
                    std::chrono::steady_clock::now() >= handshakeDeadline) {
                    updateStatus(
                        IBGatewayConnectionState::Error,
                        "IB Gateway nie zakończył uzgadniania API w ciągu "
                        "15 sekund.");
                    break;
                }

                readerSignal_.waitForSignal();
                if (!stopRequested_.load() && client->isConnected()) {
                    reader.processMsgs();
                }
            }

            flushClosedPendingCandles();
            persistNextCompletedCandle();
            for (std::size_t index = 0;
                 index < historicalRequestsStarted.size();
                 ++index) {
                if (historicalRequestsStarted[index] &&
                    client->isConnected()) {
                    client->cancelHistoricalData(
                        ibkrInstrumentRegistry[index].historicalRequestId);
                }
            }
            int activeHistoryRequestId = 0;
            {
                const std::lock_guard<std::mutex> lock(statusMutex_);
                activeHistoryRequestId = historySyncRequestId_;
            }
            if (activeHistoryRequestId != 0 && client->isConnected()) {
                client->cancelHistoricalData(activeHistoryRequestId);
            }
            for (std::size_t index = 0;
                 index < quoteRequestsStarted.size();
                 ++index) {
                if (quoteRequestsStarted[index] && client->isConnected()) {
                    client->cancelMktData(
                        ibkrInstrumentRegistry[index].quoteRequestId);
                }
            }
            client->eDisconnect();
            disconnected = true;
        }
    } catch (const std::exception& exception) {
        const std::string message =
            "Błąd podczas obsługi połączenia IBKR: " +
            std::string(exception.what());
        updateStatus(IBGatewayConnectionState::Error, message);
    } catch (...) {
        const std::string message =
            "Nieznany błąd podczas obsługi połączenia IBKR.";
        updateStatus(IBGatewayConnectionState::Error, message);
    }

    if (tradingEngine_ != nullptr) {
        tradingEngine_->onDisconnected();
    }
    if (client != nullptr && !disconnected) {
        for (std::size_t index = 0;
             index < historicalRequestsStarted.size();
             ++index) {
            if (historicalRequestsStarted[index] &&
                client->isConnected()) {
                client->cancelHistoricalData(
                    ibkrInstrumentRegistry[index].historicalRequestId);
            }
        }
        int activeHistoryRequestId = 0;
        {
            const std::lock_guard<std::mutex> lock(statusMutex_);
            activeHistoryRequestId = historySyncRequestId_;
        }
        if (activeHistoryRequestId != 0 && client->isConnected()) {
            client->cancelHistoricalData(activeHistoryRequestId);
        }
        for (std::size_t index = 0;
             index < quoteRequestsStarted.size();
             ++index) {
            if (quoteRequestsStarted[index] && client->isConnected()) {
                client->cancelMktData(
                    ibkrInstrumentRegistry[index].quoteRequestId);
            }
        }
        client->eDisconnect();
    }
    if (historySyncInProgress()) {
        failHistorySync(
            "Połączenie z IB Gateway zakończyło się przed zapisem historii.");
    }
    const IBGatewayConnectionStatus finalStatus = status();
    if (finalStatus.state == IBGatewayConnectionState::Disconnecting) {
        updateStatus(
            IBGatewayConnectionState::Disconnected,
            "Rozłączono.");
    } else if (finalStatus.state == IBGatewayConnectionState::Connected) {
        updateStatus(
            IBGatewayConnectionState::Disconnected,
            "Połączenie z IB Gateway zostało przerwane.");
    }
}

/**
 * Zmienia status pod blokadą, a obserwatora wywołuje już poza nią.
 */
void IBGatewayClient::updateStatus(
    IBGatewayConnectionState state, std::string message) {
    StatusChangedCallback callback;
    const std::string logMessage =
        state == IBGatewayConnectionState::Error ? message : std::string{};
    {
        const std::lock_guard<std::mutex> lock(statusMutex_);
        if (status_.state == state && status_.message == message) {
            return;
        }
        status_ = {state, std::move(message)};
        callback = statusChangedCallback_;
    }
    if (state == IBGatewayConnectionState::Error) {
        ErrorLogger::error(logMessage);
    }
    if (callback) {
        callback();
    }
}

/**
 * Ustawia komunikat świecy i odświeża widok bez blokowania go podczas API.
 */
void IBGatewayClient::updateCandleMessage(std::string message) {
    {
        const std::lock_guard<std::mutex> lock(statusMutex_);
        candle_.message = std::move(message);
    }
    notifyStatusChanged();
}

/**
 * Kończy bieżącą synchronizację i przekazuje błąd do logu oraz widoku.
 */
void IBGatewayClient::failHistorySync(std::string message) {
    {
        const std::lock_guard<std::mutex> lock(statusMutex_);
        if (!historySyncInProgress_) {
            return;
        }
        historySyncRequested_ = false;
        historySyncInProgress_ = false;
        historySyncRequestId_ = 0;
        historySyncDeadline_ = {};
        historySyncCursorTimestampUtc_ = 0;
        historySyncCurrentChunkEndUtc_ = 0;
        historySyncTargetTimestampUtc_ = 0;
        historySyncBackfillStartUtc_ = 0;
        historySyncBackfill_ = false;
        historySyncInstrumentPrepared_ = false;
        historySyncSymbol_.clear();
        historySyncCandles_.clear();
        candle_.message = message;
    }
    ErrorLogger::warning("Synchronizacja historii IBKR nie powiodła się: " +
                         message);
    notifyStatusChanged();
}

/**
 * Pomija niedostępny instrument i kontynuuje synchronizację pozostałych.
 * @param message Komunikat błędu zwrócony przez IBKR.
 */
void IBGatewayClient::skipCurrentHistoryInstrument(std::string message) {
    std::string symbol;
    {
        const std::lock_guard<std::mutex> lock(statusMutex_);
        if (!historySyncInProgress_) {
            return;
        }

        symbol = historySyncSymbol_;
        ++historySyncSkippedInstrumentCount_;
        ++historySyncInstrumentIndex_;
        historySyncRequestId_ = 0;
        historySyncDeadline_ = {};
        historySyncCursorTimestampUtc_ = 0;
        historySyncCurrentChunkEndUtc_ = 0;
        historySyncTargetTimestampUtc_ = 0;
        historySyncBackfillStartUtc_ = 0;
        historySyncBackfill_ = false;
        historySyncInstrumentPrepared_ = false;
        historySyncSymbol_.clear();
        historySyncCandles_.clear();

        if (historySyncInstrumentIndex_ < ibkrInstrumentRegistry.size()) {
            historySyncRequested_ = true;
            candle_.message =
                "Pominięto " + symbol + ": " + message +
                "; pobieranie kolejnego instrumentu.";
        } else {
            historySyncInProgress_ = false;
            historySyncRequested_ = false;
            candle_.message =
                "Pominięto " + symbol +
                "; synchronizacja historii zakończona. Zapisano " +
                std::to_string(historySyncSavedCandleCount_) +
                " świec; pominięto instrumentów łącznie: " +
                std::to_string(historySyncSkippedInstrumentCount_) + ".";
        }
    }

    ErrorLogger::warning(
        "Pominięto historię IBKR dla " + symbol + ": " + message);
    notifyStatusChanged();
}

/**
 * Budzi niezależny wątek, który obsługuje kolejki zapisów świec.
 * @return None.
 */
void IBGatewayClient::persistNextCompletedCandle() {
    candleSaveCondition_.notify_one();
}

/**
 * Dodaje świecę do kolejki symbolu i planuje jej sprawiedliwy zapis.
 * @param candle Zamknięta świeca oczekująca na potwierdzenie API.
 */
void IBGatewayClient::enqueueCompletedCandle(IBKRCandleData candle) {
    const std::string symbol = candle.symbol;
    std::deque<IBKRCandleData>& pendingCandles =
        completedCandlesPendingSaveBySymbol_[symbol];
    const bool wasEmpty = pendingCandles.empty();
    pendingCandles.push_back(std::move(candle));
    if (wasEmpty) {
        candleSaveReadySymbols_.push_back(symbol);
    }
    candleSaveCondition_.notify_one();
}

/**
 * Zapisuje kolejki osobno, aby ponowienie jednego symbolu nie blokowało reszty.
 * @return None; metoda działa aż do żądania zatrzymania klienta.
 */
void IBGatewayClient::runCandleSaveWorker() {
    while (true) {
        IBKRCandleData candleToSave;
        std::string selectedSymbol;
        {
            std::unique_lock<std::mutex> lock(statusMutex_);
            while (true) {
                if (candleSaveWorkerStopRequested_) {
                    return;
                }

                const auto now = std::chrono::steady_clock::now();
                const std::size_t queuedSymbolCount =
                    candleSaveReadySymbols_.size();
                bool retryDeadlineAvailable = false;
                std::chrono::steady_clock::time_point earliestRetry{};
                for (std::size_t index = 0;
                     index < queuedSymbolCount;
                     ++index) {
                    std::string symbol =
                        std::move(candleSaveReadySymbols_.front());
                    candleSaveReadySymbols_.pop_front();
                    const auto pending =
                        completedCandlesPendingSaveBySymbol_.find(symbol);
                    if (pending ==
                            completedCandlesPendingSaveBySymbol_.end() ||
                        pending->second.empty()) {
                        continue;
                    }

                    const auto retryAt =
                        candleSaveRetryAtBySymbol_.find(symbol);
                    if (retryAt != candleSaveRetryAtBySymbol_.end() &&
                        now < retryAt->second) {
                        candleSaveReadySymbols_.push_back(symbol);
                        if (!retryDeadlineAvailable ||
                            retryAt->second < earliestRetry) {
                            earliestRetry = retryAt->second;
                            retryDeadlineAvailable = true;
                        }
                        continue;
                    }

                    selectedSymbol = std::move(symbol);
                    candleToSave = pending->second.front();
                    break;
                }
                if (!selectedSymbol.empty()) {
                    break;
                }
                if (retryDeadlineAvailable) {
                    candleSaveCondition_.wait_until(lock, earliestRetry);
                } else {
                    candleSaveCondition_.wait(lock);
                }
            }
        }

        bool candleSaved = false;
        std::size_t savedSignalCount = 0;
        std::string saveError;
        if (!CandleHistoryClient::saveIbkrCandle(
                candleToSave, candleSaved, savedSignalCount, saveError)) {
            std::size_t retryCount = 0;
            {
                const std::lock_guard<std::mutex> lock(statusMutex_);
                candleSaveRetryAtBySymbol_[selectedSymbol] =
                    std::chrono::steady_clock::now() + candleSaveRetryDelay;
                retryCount =
                    ++candleSaveRetryCountBySymbol_[selectedSymbol];
                candleSaveReadySymbols_.push_back(selectedSymbol);
            }
            ErrorLogger::warning(
                "Nie udało się zapisać zamkniętej świecy IBKR dla " +
                selectedSymbol + " (attempt=" +
                std::to_string(retryCount) + ", request=" +
                std::to_string(candleToSave.timestampUtc) +
                ") w candles_IBKR: " + saveError);
            if (selectedSymbol == "EUR/USD") {
                updateCandleMessage(
                    "Nie udało się zapisać zamkniętej świecy IBKR "
                    "w candles_IBKR: " + saveError);
            }
            continue;
        }

        if (!saveError.empty()) {
            ErrorLogger::warning(
                "Lokalne API zapisało świecę IBKR dla " + selectedSymbol +
                ", ale przetwarzanie strategii nie zakończyło się poprawnie: " +
                saveError);
        }
        if (!candleSaved) {
            ErrorLogger::warning(
                "Pominięto zamkniętą świecę IBKR dla " +
                selectedSymbol + ", ponieważ rynek był zamknięty.");
        }
        if (candleSaved && savedSignalCount > 0) {
            SignalSavedCallback signalSavedCallback;
            {
                const std::lock_guard<std::mutex> lock(statusMutex_);
                signalSavedCallback = signalSavedCallback_;
            }
            if (!signalSavedCallback) {
                ErrorLogger::warning(
                    "Nie ustawiono obsługi dźwięku dla nowych sygnałów IBKR.");
            } else if (!signalSavedCallback(savedSignalCount)) {
                ErrorLogger::error(
                    "Nie udało się odtworzyć dźwięku dla sygnałów IBKR.");
            }
        }

        {
            const std::lock_guard<std::mutex> lock(statusMutex_);
            auto pending =
                completedCandlesPendingSaveBySymbol_.find(selectedSymbol);
            if (pending != completedCandlesPendingSaveBySymbol_.end()) {
                if (!pending->second.empty() &&
                    pending->second.front().timestampUtc ==
                        candleToSave.timestampUtc) {
                    pending->second.pop_front();
                }
                if (pending->second.empty()) {
                    completedCandlesPendingSaveBySymbol_.erase(pending);
                } else {
                    candleSaveReadySymbols_.push_back(selectedSymbol);
                }
            }
            candleSaveRetryAtBySymbol_.erase(selectedSymbol);
            candleSaveRetryCountBySymbol_.erase(selectedSymbol);
        }
    }
}

/**
 * Ustawia status bid/ask i odświeża widok poza blokadą.
 */
void IBGatewayClient::updateQuoteMessage(std::string message) {
    {
        const std::lock_guard<std::mutex> lock(statusMutex_);
        quote_.message = std::move(message);
    }
    notifyStatusChanged();
}

/**
 * Kopiuje funkcję widoku pod blokadą i wywołuje ją już poza blokadą.
 */
void IBGatewayClient::notifyStatusChanged() {
    StatusChangedCallback callback;
    {
        const std::lock_guard<std::mutex> lock(statusMutex_);
        callback = statusChangedCallback_;
    }
    if (callback) {
        callback();
    }
}

/**
 * Rozpoznaje komunikaty o stanie farm danych, które nie oznaczają błędu API.
 */
bool IBGatewayClient::isInformationalError(int errorCode) {
    return errorCode == 2107 || errorCode == 2108;
}
