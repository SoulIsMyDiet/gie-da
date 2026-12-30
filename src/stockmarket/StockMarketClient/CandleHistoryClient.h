#pragma once

#include <array>
#include <cstdint>
#include <map>
#include <string>
#include <vector>

#include "CandlesDataClient.h"
#include "TransactionDetailsModel.h"

/**
 * Przechowuje zamkniętą świecę i kwotowania BID/ASK pobrane z IBKR.
 */
struct IBKRCandleData {
    std::string symbol;
    std::int64_t timestampUtc = 0;
    double open = 0.0;
    double high = 0.0;
    double low = 0.0;
    double close = 0.0;
    std::string volume;
    bool bidAvailable = false;
    double bid = 0.0;
    bool askAvailable = false;
    double ask = 0.0;
};

/**
 * Przechowuje dane świecy zwracane przez jeden z raportów źródłowych.
 */
struct CandleReportEntry {
    std::string symbol;
    std::string timeframe;
    std::string datetime;
    std::string insertDate;
    std::string open;
    std::string high;
    std::string low;
    std::string close;
    std::string volume;
    std::string priceBasis;
    std::string bid;
    std::string ask;
    std::string environment;
};

/**
 * Opisuje jeden wymiar grupowania lub analizowaną wartość eksportu raportu.
 */
struct TransactionExportOption {
    std::string key;
    std::string label;
    // Kolor wartości w formacie #RRGGBB; pusty dla wymiarów grupowania.
    std::string color;
};

/**
 * Katalog wymiarów grupowania i analizowanych wartości udostępniany przez API.
 */
struct TransactionExportCatalog {
    std::vector<TransactionExportOption> dimensions;
    std::vector<TransactionExportOption> metrics;
};

/**
 * Konfiguracja eksportu raportu transakcji (PDF lub paczka dla LLM).
 */
struct TransactionExportConfig {
    std::string startDate;
    std::string endDate;
    std::map<std::string, std::vector<std::string>> filters;
    std::vector<std::string> groupBy;
    std::vector<std::string> metrics;
    bool includeReasons = false;
    // Klucze wariantów TP/SL zestawianych w PDF (co najmniej jeden).
    std::vector<std::string> variants{"original"};
};

/**
 * Przechowuje wartość i polską etykietę opcji filtra raportu transakcji.
 */
struct TransactionReportFilterOption {
    std::string value;
    std::string label;
};

/**
 * Przechowuje algorytm i przypisany do niego prompt z rejestru.
 */
struct PromptRegistryAlgorithm {
    std::uint64_t id = 0;
    std::string name;
    std::string provider;
    std::string instrument;
    std::string type;
    std::string promptId;
};

/**
 * Jeden wiersz rejestru promptów weryfikujących: para algorytm + AI wraz
 * z aktualnie przypisaną wersją. Przy braku przypisania promptId wskazuje
 * domyślną rodzinę algorytmu, jeśli została zdefiniowana.
 */
struct VerificationPromptRow {
    std::uint64_t algorithmId = 0;
    std::string algorithmName;
    std::string providerId;
    std::string providerLabel;
    std::uint64_t promptId = 0;
    std::uint64_t versionId = 0;
    std::string version;
    bool assigned = false;
};

/**
 * Wersja promptu dostępna do wyboru dla jednej pary algorytm + AI.
 */
struct VerificationPromptVersionChoice {
    std::uint64_t versionId = 0;
    std::string version;
    bool current = false;
};

/**
 * Przechowuje listę algorytmów oraz ID promptów dostępnych w rejestrze.
 */
struct PromptRegistryData {
    std::vector<VerificationPromptRow> verificationRows;
    std::vector<PromptRegistryAlgorithm> algorithms;
    std::vector<std::string> promptIds;
};

/**
 * Przechowuje dane jednej strony dynamicznego raportu transakcji.
 */
struct TransactionReportPage {
    bool hasNextPage = false;
    std::size_t pageCount = 1;
    std::vector<std::vector<std::string>> rows;
    // Źródło spreadu każdego wiersza, gdy wybrano kolumnę Spread.
    std::vector<std::string> spreadSources;
    std::vector<std::string> summary;
    std::string signalStatusSummary;
    std::string signalStatus60Summary;
    std::string transactionStatusSummary;
};

/**
 * Przechowuje źródło porównawcze i dostępność porównywalnych kwotowań oraz wolumenu.
 */
struct CandleComparisonSource {
    std::string id;
    std::string name;
    bool hasBidAsk = false;
    bool hasComparableVolume = false;
};

/**
 * Przechowuje różnice IBKR minus drugie źródło dla jednej świecy M1.
 */
struct CandleComparisonEntry {
    std::string candleTime;
    // Kolejność różnic: Open, High, Low, Close, Volume i spread.
    std::array<std::string, 6> differences;
};

/**
 * Przechowuje stan jednej brakującej świecy i czasy jej obsługi.
 */
struct CandleGapReportEntry {
    std::string symbol;
    std::string candleDatetimeUtc;
    std::string status;
    std::string detectedAtUtc;
    std::string filledAtUtc;
};

/**
 * Przechowuje wszystkie kolumny jednego wpisu tabeli sygnałów.
 */
struct SignalReportEntry {
    std::string id;
    std::string datetime;
    std::string product;
    std::string direction;
    std::string algorithmName;
    std::string aiDecision;
    std::string transactionId;
    std::string candlesCount;
    std::string signalParameters;
    std::string averageSaldo20Minutes;
    std::string maxProfitAfter20Minutes;
};

/**
 * Przechowuje podsumowania wyliczone dla wszystkich sygnałów po filtracji.
 */
struct SignalReportSummary {
    std::string averageSaldo20Minutes;
    std::string maxProfitAfter20Minutes;
};

/**
 * Przechowuje zapisany wynik jednego weryfikatora dla jednego trybu.
 */
struct SignalAIVerification {
    std::string aiName;
    std::string mode;
    std::string decision;
    std::string reason;
};

/**
 * Przechowuje salda świec i wyniki zagregowane przypisane do sygnału.
 */
struct SignalPotentialDetails {
    std::string saldo20;
    std::string bestCandle20Minute;
    std::string deal100Pln20;
    std::string averageSpread;
    std::string bestCandle60Minute;
    std::string saldo60;
    std::string deal100Pln60;
    std::string averageSaldo20Minutes;
    std::string averageSaldo60Minutes;
    bool potentialCalculated = false;
    bool potentialAvailable = false;
    std::array<std::string, 60> candleBalances{};
    std::vector<SignalAIVerification> aiVerifications;
};

/**
 * Przechowuje świecę pobraną z bazy do analizy algorytmem Grok-45.
 */
struct SignalCandleData {
    std::int64_t timestamp = 0;
    double open = 0.0;
    double high = 0.0;
    double low = 0.0;
    double close = 0.0;
    double volume = 0.0;
};

/**
 * Przechowuje zweryfikowaną stronę identyfikatorów powiadomień Groka.
 */
struct GrokNotificationPage {
    std::vector<std::uint64_t> ids;
    std::uint64_t nextCursor = 0;
    bool hasMore = false;
};

class CandleHistoryClient {
public:
    /**
     * Pobiera bieżący kursor startowy, pomijający dotychczasowe sygnały Groka.
     * @param cursor Otrzymuje największy istniejący identyfikator.
     * @param error Otrzymuje opis błędu żądania lub odpowiedzi.
     * @return true, jeśli kursor został poprawnie odczytany.
     */
    static bool fetchGrokNotificationCursor(
        std::uint64_t& cursor, std::string& error);

    // Backend
    /**
     * Pobiera liczbę nowych sygnałów ze świec cTrader; API zeruje licznik.
     * @param signalCount Otrzymuje liczbę dźwięków do odtworzenia.
     * @param error Otrzymuje opis błędu żądania lub odpowiedzi.
     * @return true, jeśli odpowiedź zawierała poprawną liczbę.
     */
    static bool fetchCtraderSignalSounds(
        std::size_t& signalCount, std::string& error);

    /**
     * Pobiera i w całości sprawdza stronę nowych powiadomień Groka.
     * @param afterId Ostatni obsłużony identyfikator.
     * @param page Otrzymuje poprawną stronę bez zmiany przy błędzie.
     * @param error Otrzymuje opis błędu żądania lub odpowiedzi.
     * @return true, jeśli odpowiedź jest poprawna i spójna z kursorem.
     */
    static bool fetchGrokNotifications(
        std::uint64_t afterId, GrokNotificationPage& page, std::string& error);

    /**
     * Pobiera identyfikatory oczekujących powiadomień strategii USD/MXN.
     * @param notificationIds Otrzymuje identyfikatory w kolejności odtworzenia.
     * @param error Otrzymuje opis błędu żądania lub odpowiedzi.
     * @return true, jeśli odpowiedź API zawiera poprawną listę identyfikatorów.
     */
    static bool fetchUsdmxnNotificationIds(
        std::vector<std::uint64_t>& notificationIds, std::string& error);

    /**
     * Potwierdza w API odtworzenie powiadomienia USD/MXN.
     * @param notificationId Identyfikator odtworzonego powiadomienia.
     * @param error Otrzymuje opis błędu żądania lub odpowiedzi.
     * @return true, jeśli powiadomienie zostało potwierdzone.
     */
    static bool acknowledgeUsdmxnNotification(
        std::uint64_t notificationId, std::string& error);

    /**
     * Pobiera identyfikatory oczekujących powiadomień strategii USD/JPY.
     * @param notificationIds Otrzymuje identyfikatory w kolejności odtworzenia.
     * @param error Otrzymuje opis błędu żądania lub odpowiedzi.
     * @return true, jeśli odpowiedź API zawiera poprawną listę identyfikatorów.
     */
    static bool fetchUsdjpyNotificationIds(
        std::vector<std::uint64_t>& notificationIds, std::string& error);

    /**
     * Oznacza powiadomienie USD/JPY jako obsłużone w API.
     * @param notificationId Identyfikator obsługiwanego powiadomienia.
     * @param error Otrzymuje opis błędu, jeśli potwierdzenie się nie powiedzie.
     * @return true, jeśli powiadomienie zostało potwierdzone.
     */
    static bool acknowledgeUsdjpyNotification(
        std::uint64_t notificationId, std::string& error);

    /**
     * Zapisuje świecę w lokalnym API historii rynkowej.
     * @param symbol Symbol instrumentu, którego dotyczy świeca.
     * @param candle Dane OHLCV i czas otwarcia świecy w UTC.
     * @param newlyDetectedGapCount Otrzymuje liczbę nowo wykrytych luk.
     * @param savedSignalCount Otrzymuje liczbę nowych rekordów sygnałów
     *        przekazywanych bezpośrednio w odpowiedzi API.
     * @param error Otrzymuje opis błędu, jeśli zapis się nie powiedzie.
     * @param candleSavedDespiteError Opcjonalnie otrzymuje true, gdy świeca
     *        została zapisana, ale dalsza analiza zakończyła się błędem.
     * @return true po pełnym zapisie; false również wtedy, gdy zapis świecy
     *         potwierdzono, ale dalsza analiza zwróciła poprawnie oznaczone 503.
     */
    static bool saveCandle(
        const std::string& symbol,
        const CandleData& candle,
        std::size_t& newlyDetectedGapCount,
        std::size_t& savedSignalCount,
        std::string& error,
        bool* candleSavedDespiteError = nullptr);

    /**
     * Zapisuje świecę IBKR i uruchamia w API strategie dla zamkniętej świecy.
     * @param candle Świeca instrumentu z czasem UTC i opcjonalnymi kwotowaniami.
     * @param candleSaved Otrzymuje true, jeśli rynek był otwarty i zapisano świecę.
     * @param savedSignalCount Otrzymuje liczbę nowych sygnałów do powiadomienia.
     * @param error Otrzymuje opis błędu żądania lub częściowej awarii strategii.
     * @return true, gdy odpowiedź API zawiera poprawny status i liczniki.
     * @throws std::bad_alloc, jeśli nie można przygotować żądania.
     */
    static bool saveIbkrCandle(
        const IBKRCandleData& candle,
        bool& candleSaved,
        std::size_t& savedSignalCount,
        std::string& error);

    /**
     * Pobiera ostatni zapisany czas świecy IBKR dla instrumentu.
     * @param symbol Symbol instrumentu skonfigurowanego w lokalnym API.
     * @param timestampUtc Otrzymuje czas UTC albo zero, jeśli brak świec.
     * @param error Otrzymuje opis błędu zapytania lub odpowiedzi.
     * @return true, jeśli API zwróciło poprawny czas.
     */
    static bool fetchLatestIbkrCandleTime(
        const std::string& symbol,
        std::int64_t& timestampUtc,
        std::string& error);

    /**
     * Zapisuje paczkę świec IBKR bez uruchamiania algorytmów.
     * @param candles Świece jednego instrumentu, uporządkowane chronologicznie.
     * @param savedCandleCount Otrzymuje liczbę świec zaakceptowanych przez API.
     * @param error Otrzymuje opis błędu walidacji lub żądania.
     * @return true, jeśli API poprawnie obsłużyło całą paczkę.
     * @throws std::bad_alloc, jeśli nie można przygotować żądania.
     */
    static bool saveIbkrCandles(
        const std::vector<IBKRCandleData>& candles,
        std::size_t& savedCandleCount,
        std::string& error);

    /**
     * Pobiera listę instrumentów aktywnych w konfiguracji lokalnego API.
     * @param symbols Otrzymuje unikalne symbole w kolejności konfiguracji.
     * @param error Otrzymuje opis błędu, jeśli odpowiedź jest nieprawidłowa.
     * @return true, jeśli API zwróciło co najmniej jeden prawidłowy symbol.
     */
    static bool fetchMonitoredSymbols(
        std::vector<std::string>& symbols, std::string& error);

    /**
     * Pobiera symbole, których sesje są aktualnie otwarte.
     * @param symbols Otrzymuje unikalne symbole; lista może być pusta.
     * @param error Otrzymuje opis błędu, jeśli odpowiedź jest nieprawidłowa.
     * @return true, jeśli API zwróciło prawidłową listę.
     */
    static bool fetchOpenSymbols(
        std::vector<std::string>& symbols, std::string& error);

    /**
     * Pobiera wszystkie sentencje z lokalnej bazy do losowania po stronie C++.
     * @param sentences Otrzymuje sentencje w kolejności ich zapisania.
     * @param error Otrzymuje opis błędu żądania lub niepoprawnej odpowiedzi.
     * @return true, jeśli API zwróciło co najmniej jedną prawidłową sentencję.
     */
    static bool fetchDailySentences(
        std::vector<std::string>& sentences, std::string& error);

    /**
     * Pobiera ostatnie świece EUR/USD do analizy wskaźników.
     * @param maximumCandles Maksymalna liczba świec do pobrania (1-100).
     * @param candles Otrzymuje świece uporządkowane chronologicznie.
     * @param error Otrzymuje opis błędu, jeśli odczyt się nie powiedzie.
     * @return true, jeśli API zwróciło poprawne dane świec.
     */
    static bool fetchLatestAnalysisCandles(
        std::size_t maximumCandles,
        std::vector<SignalCandleData>& candles,
        std::string& error);

    /**
     * Pobiera historię M1 w TSV do budowania kontekstu prompta.
     * @param symbol Symbol instrumentu.
     * @param limit Maksymalna liczba zamkniętych świec (1-1000).
     * @param response Otrzymuje wiersze z czasem UTC, OHLC i flagą luki.
     * @param error Otrzymuje opis błędu żądania lub odpowiedzi.
     * @return true, jeśli lokalne API zwróciło poprawną odpowiedź.
     */
    static bool fetchPromptCandleHistory(
        const std::string& symbol,
        std::size_t limit,
        std::string& response,
        std::string& error);

    /**
     * Zapisuje wygenerowany sygnał Grok-45; API pomija duplikaty tej samej świecy.
     * @param signalJson Pełny dokument JSON zwrócony przez algorytm.
     * @param signalSaved Otrzymuje informację, czy utworzono nowy wpis.
     * @param error Otrzymuje opis błędu, jeśli zapis się nie powiedzie.
     * @return true, jeśli API poprawnie obsłużyło żądanie.
     */
    static bool saveGeneratedSignal(
        const std::string& signalJson,
        bool& signalSaved,
        std::string& error);

    /**
     * Pobiera z bazy do 1000 brakujących minut dla wskazanego symbolu.
     * @param symbol Symbol instrumentu, którego dotyczy historia.
     * @param hasExistingCandles Otrzymuje informację, czy baza zawiera już świece.
     * @param missingTimes Otrzymuje brakujące znaczniki czasu UTC.
     * @param totalMissingCount Otrzymuje łączną liczbę wykrytych luk.
     * @param error Otrzymuje opis błędu, jeśli odczyt się nie powiedzie.
     * @return true, jeśli lokalne API zwróciło poprawny plan uzupełnienia.
     */
    static bool fetchMissingCandleTimes(
        const std::string& symbol,
        bool& hasExistingCandles,
        std::vector<std::string>& missingTimes,
        std::size_t& totalMissingCount,
        std::string& error);

    /**
     * Zapisuje paczkę świec w jednym żądaniu do lokalnego API.
     * @param symbol Symbol instrumentu, którego dotyczą świece.
     * @param candles Świece zapisane w formacie czasu UTC.
     * @param savedCandleCount Otrzymuje liczbę świec przyjętych przez API.
     * @param latestSavedDatetime Otrzymuje czas UTC najnowszej zapisanej świecy.
     * @param error Otrzymuje opis błędu, jeśli zapis się nie powiedzie.
     * @return true, jeśli API potwierdzi zapis paczki.
     */
    static bool saveCandles(
        const std::string& symbol,
        const std::vector<CandleData>& candles,
        std::size_t& savedCandleCount,
        std::string& latestSavedDatetime,
        std::string& error);

    /**
     * Pobiera stronę zawierającą do 20 świec, od najnowszych.
     * @param page Numer strony liczony od zera.
     * @param candles Otrzymuje dane świec.
     * @param hasNextPage Otrzymuje informację, czy istnieje kolejna strona.
     * @param error Otrzymuje opis błędu, jeśli pobranie się nie powiedzie.
     * @return true, jeśli API zwróciło poprawną stronę.
     */
    static bool fetchCandlePage(
        std::size_t page,
        std::vector<CandleReportEntry>& candles,
        bool& hasNextPage,
        std::string& error);

    /**
     * Pobiera stronę 20 najnowszych świec z tabeli IBKR.
     * @param page Numer strony liczony od zera.
     * @param candles Otrzymuje dane świec IBKR.
     * @param hasNextPage Otrzymuje informację, czy istnieje kolejna strona.
     * @param error Otrzymuje opis błędu, jeśli pobranie się nie powiedzie.
     * @return true, jeśli API zwróciło poprawną stronę.
     */
    static bool fetchIbkrCandlePage(
        std::size_t page,
        std::vector<CandleReportEntry>& candles,
        bool& hasNextPage,
        std::string& error);

    /**
     * Pobiera instrumenty i interwały dostępne w tabeli świec cTrader.
     * @param instruments Otrzymuje unikalne symbole cTrader.
     * @param timeframes Otrzymuje unikalne interwały cTrader.
     * @param error Otrzymuje opis błędu pobierania lub formatu odpowiedzi.
     * @return true, jeśli API zwróciło poprawne opcje filtrów.
     */
    static bool fetchCTraderCandleFilterOptions(
        std::vector<std::string>& instruments,
        std::vector<std::string>& timeframes,
        std::string& error);

    /**
     * Pobiera stronę świec wyłącznie z tabeli cTrader.
     * @param page Numer strony liczony od zera.
     * @param symbol Wybrany instrument; pusty tekst oznacza wszystkie.
     * @param timeframe Wybrany interwał; pusty tekst oznacza wszystkie.
     * @param candles Otrzymuje dane cTrader.
     * @param hasNextPage Otrzymuje informację, czy istnieje kolejna strona.
     * @param error Otrzymuje opis błędu, jeśli pobranie się nie powiedzie.
     * @return true, jeśli API zwróciło poprawną stronę.
     */
    static bool fetchCTraderCandlePage(
        std::size_t page,
        const std::string& symbol,
        const std::string& timeframe,
        std::vector<CandleReportEntry>& candles,
        bool& hasNextPage,
        std::string& error);

    /**
     * Pobiera katalog źródeł, z którymi można porównać dane IBKR.
     * @param sources Otrzymuje źródła i ich nazwy widoczne w widoku.
     * @param error Otrzymuje opis błędu pobierania lub formatu odpowiedzi.
     * @return true, jeśli API zwróciło poprawny katalog.
     */
    static bool fetchCandleComparisonSources(
        std::vector<CandleComparisonSource>& sources,
        std::string& error);

    /**
     * Pobiera instrumenty mające dopasowane świece dla wybranego źródła.
     * @param sourceId Klucz źródła zwrócony przez katalog API.
     * @param instruments Otrzymuje posortowaną listę symboli.
     * @param error Otrzymuje opis błędu pobierania lub formatu odpowiedzi.
     * @return true, jeśli API zwróciło poprawną listę.
     */
    static bool fetchCandleComparisonInstruments(
        const std::string& sourceId,
        std::vector<std::string>& instruments,
        std::string& error);

    /**
     * Pobiera stronę dopasowanych różnic IBKR i wybranego źródła po UTC.
     * @param sourceId Klucz źródła zwrócony przez katalog API.
     * @param instrument Opcjonalny instrument do filtrowania.
     * @param page Numer strony liczony od zera.
     * @param candles Otrzymuje czas i różnice dopasowanych świec.
     * @param hasNextPage Otrzymuje informację, czy istnieje kolejna strona.
     * @param error Otrzymuje opis błędu pobierania lub odpowiedzi API.
     * @return true, jeśli API zwróciło poprawną stronę.
     */
    static bool fetchCandleComparisonPage(
        const std::string& sourceId,
        const std::string& instrument,
        std::size_t page,
        std::vector<CandleComparisonEntry>& candles,
        bool& hasNextPage,
        std::string& error);

    /**
     * Pobiera stronę do 10 świec z podanego zakresu dat.
     * @param startDate Początkowa data w formacie YYYY-MM-DD.
     * @param endDate Końcowa data w formacie YYYY-MM-DD, włącznie.
     * @param page Numer strony liczony od zera.
     * @param candles Otrzymuje świece z wybranego zakresu dat.
     * @param hasNextPage Otrzymuje informację, czy istnieje kolejna strona.
     * @param error Otrzymuje opis błędu pobierania lub odpowiedzi API.
     * @return true, jeśli API zwróciło poprawną stronę świec.
     */
    static bool fetchFilteredCandlePage(
        const std::string& startDate,
        const std::string& endDate,
        std::size_t page,
        std::vector<CandleReportEntry>& candles,
        bool& hasNextPage,
        std::string& error);

    /**
     * Pobiera aktualne wartości dla filtrów dynamicznych raportu transakcji.
     * @param options Otrzymuje listę opcji pogrupowaną według pola raportu.
     * @param error Otrzymuje opis błędu pobierania lub odpowiedzi API.
     * @return true, jeśli API zwróciło poprawne opcje filtrów.
     * @throws std::bad_alloc Gdy nie można przydzielić pamięci na opcje.
     */
    static bool fetchTransactionReportOptions(
        std::map<std::string, std::vector<TransactionReportFilterOption>>& options,
        std::string& error);

    /**
     * Pobiera tabelę algorytmów i dostępne ID jednego rodzaju promptów.
     * @param promptType Rodzaj rejestru: algorithm albo verification.
     * @param registry Otrzymuje listę algorytmów i promptów.
     * @param error Otrzymuje opis błędu API lub nieprawidłowej odpowiedzi.
     * @return true, jeśli odpowiedź rejestru była poprawna.
     */
    static bool fetchPromptRegistry(
        const std::string& promptType,
        PromptRegistryData& registry,
        std::string& error);

    /**
     * Pobiera pełną, nieobciętą treść wskazanego promptu.
     * @param promptType Rodzaj rejestru: algorithm albo verification.
     * @param promptId ID promptu.
     * @param content Otrzymuje treść promptu UTF-8.
     * @param error Otrzymuje opis błędu API lub kodowania.
     * @return true, jeśli pełna treść została odczytana.
     */
    static bool fetchPromptContent(
        const std::string& promptType,
        std::uint64_t promptId,
        std::string& content,
        std::string& error);

    /**
     * Tworzy prompt albo zapisuje nową wersję treści istniejącego promptu.
     * @param promptType Rodzaj rejestru: algorithm albo verification.
     * @param promptId ID do edycji albo zero dla nowego promptu.
     * @param content Pełna treść UTF-8, bez skracania.
     * @param savedPromptId Otrzymuje stabilne ID utworzonego lub zmienionego wpisu.
     * @param error Otrzymuje opis błędu żądania lub odpowiedzi.
     * @return true, jeśli zapis został zaakceptowany przez API.
     */
    static bool savePromptContent(
        const std::string& promptType,
        std::uint64_t promptId,
        const std::string& content,
        std::uint64_t& savedPromptId,
        std::string& error);

    /**
     * Pobiera niezmienną treść jednej wersji promptu weryfikującego.
     * @param versionId ID rekordu wersji.
     * @param content Otrzymuje treść UTF-8.
     * @param error Otrzymuje opis błędu.
     * @return true, jeśli treść odczytano.
     */
    static bool fetchVerificationVersionContent(
        std::uint64_t versionId,
        std::string& content,
        std::string& error);

    /**
     * Tworzy nową wersję promptu weryfikującego (nigdy nie nadpisuje starej).
     * @param baseVersionId Wersja, z której wywodzi się nowa.
     * @param content Pełna treść nowej wersji.
     * @param algorithmId Algorytm pary do przypisania albo 0 bez przypisania.
     * @param providerId ID dostawcy AI pary (puste bez przypisania).
     * @param createdVersion Otrzymuje numer utworzonej wersji, np. "1.1".
     * @param error Otrzymuje opis błędu.
     * @return true, jeśli wersję utworzono.
     */
    static bool createVerificationPromptVersion(
        std::uint64_t baseVersionId,
        const std::string& content,
        std::uint64_t algorithmId,
        const std::string& providerId,
        std::string& createdVersion,
        std::string& error);

    /**
     * Pobiera wersje promptu dostępne wyłącznie dla jednej pary algorytm + AI.
     * @param algorithmId ID algorytmu.
     * @param providerId Techniczne ID dostawcy AI.
     * @param choices Otrzymuje wersje od najnowszej.
     * @param error Otrzymuje opis błędu.
     * @return true, jeśli lista została pobrana.
     */
    static bool fetchVerificationPairVersions(
        std::uint64_t algorithmId,
        const std::string& providerId,
        std::vector<VerificationPromptVersionChoice>& choices,
        std::string& error);

    /**
     * Przypisuje wersję promptu wyłącznie jednej parze algorytm + dostawca AI.
     * @param algorithmId ID algorytmu.
     * @param providerId Techniczne ID dostawcy AI.
     * @param versionId ID rekordu wersji promptu.
     * @param error Otrzymuje opis błędu.
     * @return true, jeśli przypisanie zapisano.
     */
    static bool assignVerificationPromptVersion(
        std::uint64_t algorithmId,
        const std::string& providerId,
        std::uint64_t versionId,
        std::string& error);

    /**
     * Przypisuje jedną wersję atomowo do wszystkich wskazanych par.
     * @param rows Pary algorytm + dostawca wybrane w rejestrze.
     * @param versionId ID wspólnej wersji promptu.
     * @param updatedCount Otrzymuje liczbę zatwierdzonych przypisań.
     * @param error Otrzymuje opis błędu API lub odpowiedzi.
     * @return true, jeśli API potwierdziło wszystkie przypisania.
     */
    static bool assignVerificationPromptVersions(
        const std::vector<VerificationPromptRow>& rows,
        std::uint64_t versionId,
        std::uint64_t& updatedCount,
        std::string& error);

    /**
     * Pobiera stronę wybranych kolumn raportu oraz wiersz podsumowania.
     * @param startDate Początkowa data w formacie YYYY-MM-DD.
     * @param endDate Końcowa data w formacie YYYY-MM-DD, włącznie.
     * @param page Numer strony liczony od zera.
     * @param columns Klucze kolumn, które mają zostać zwrócone.
     * @param filters Wartości filtrów wybranych dla poszczególnych kolumn.
     * @param candleMinute Numer świecy wybranej w raporcie; 0 oznacza brak.
     * @param includePendingResults true pokazuje też transakcje bez wyliczonej
     * wartości sygnału (20 min).
     * @param report Otrzymuje maksymalnie 10 rekordów, podsumowanie i liczbę stron.
     * @param error Otrzymuje opis błędu pobierania lub odpowiedzi API.
     * @param variant Klucz wariantu TP/SL (original, safe, moderate_tp,
     * moderate_sl, risky), względem którego liczone są wartości i filtry.
     * @param startTime Opcjonalna lokalna godzina początku zakresu HH:MM.
     * @param endTime Opcjonalna lokalna godzina końca zakresu HH:MM.
     * @return true, jeśli API zwróciło poprawną stronę raportu.
     * @throws std::bad_alloc Gdy nie można przydzielić pamięci na odpowiedź.
     */
    static bool fetchTransactionReportPage(
        const std::string& startDate,
        const std::string& endDate,
        std::size_t page,
        const std::vector<std::string>& columns,
        const std::map<std::string, std::vector<std::string>>& filters,
        int candleMinute,
        bool includePendingResults,
        TransactionReportPage& report,
        std::string& error,
        const std::string& variant = "original",
        const std::string& startTime = {},
        const std::string& endTime = {});

    /**
     * Pobiera katalog wymiarów grupowania i analizowanych wartości eksportu.
     * @param catalog Otrzymuje wymiary i wartości z etykietami oraz kolorami.
     * @param error Otrzymuje opis błędu transportu lub formatu odpowiedzi.
     * @return true, jeśli API zwróciło poprawny katalog.
     * @throws std::bad_alloc Gdy nie można przydzielić pamięci na odpowiedź.
     */
    static bool fetchTransactionExportCatalog(
        TransactionExportCatalog& catalog,
        std::string& error);

    /**
     * Zlicza rekordy, które trafią do eksportu (wszystkie strony, bez rekordów w toku).
     * @param config Zakres dat i filtry raportu.
     * @param transactionCount Otrzymuje liczbę transakcji.
     * @param signalCount Otrzymuje liczbę unikalnych sygnałów.
     * @param error Otrzymuje opis błędu.
     * @return true, jeśli API zwróciło poprawne liczności.
     * @throws std::bad_alloc Gdy nie można przydzielić pamięci na żądanie.
     */
    static bool countTransactionExport(
        const TransactionExportConfig& config,
        std::size_t& transactionCount,
        std::size_t& signalCount,
        std::string& error);

    /**
     * Pobiera gotowy plik eksportu raportu transakcji.
     * @param config Konfiguracja raportu.
     * @param llmArchive true dla paczki ZIP dla LLM, false dla raportu PDF.
     * @param content Otrzymuje bajty pliku.
     * @param error Otrzymuje opis błędu wraz ze szczegółami z API.
     * @return true, jeśli plik pobrano w całości.
     * @throws std::bad_alloc Gdy nie można przydzielić pamięci na plik.
     */
    static bool downloadTransactionExport(
        const TransactionExportConfig& config,
        bool llmArchive,
        std::string& content,
        std::string& error);

    /**
     * Pobiera stronę 20 wpisów z historii brakujących świec.
     * @param page Numer strony liczony od zera.
     * @param gaps Otrzymuje wpisy luk świecowych.
     * @param hasNextPage Otrzymuje informację, czy istnieje kolejna strona.
     * @param error Otrzymuje opis błędu, jeśli pobranie się nie powiedzie.
     * @return true, jeśli lokalne API zwróciło poprawną stronę.
     */
    static bool fetchCandleGapPage(
        std::size_t page,
        std::vector<CandleGapReportEntry>& gaps,
        bool& hasNextPage,
        std::string& error);

    /**
     * Pobiera stronę sygnałów z datami, multiselectami i wynikiem po 20 minutach.
     * @param startDate Początkowa data YYYY-MM-DD albo pusty tekst bez filtra.
     * @param endDate Końcowa data YYYY-MM-DD albo pusty tekst bez filtra.
     * @param page Numer strony liczony od zera.
     * @param filters Zaznaczone wartości filtrów.
     * @param signals Otrzymuje wpisy sygnałów z bazy.
     * @param summary Otrzymuje średnie saldo i sumę maksymalnych zysków.
     * @param hasNextPage Otrzymuje informację, czy istnieje kolejna strona.
     * @param pageCount Otrzymuje całkowitą liczbę stron.
     * @param error Otrzymuje opis błędu, jeśli pobranie się nie powiedzie.
     * @return true, jeśli lokalne API zwróciło poprawną stronę.
     */
    static bool fetchSignalPage(
        const std::string& startDate,
        const std::string& endDate,
        std::size_t page,
        const std::map<std::string, std::vector<std::string>>& filters,
        std::vector<SignalReportEntry>& signals,
        SignalReportSummary& summary,
        bool& hasNextPage,
        std::size_t& pageCount,
        std::string& error);

    /**
     * Pobiera instrumenty i algorytmy dostępne w filtrach widoku sygnałów.
     * @param options Otrzymuje listy opcji pogrupowane według nazwy filtra.
     * @param error Otrzymuje opis błędu pobierania lub odpowiedzi API.
     * @return true, jeśli API zwróciło poprawne listy opcji.
     */
    static bool fetchSignalReportOptions(
        std::map<std::string, std::vector<TransactionReportFilterOption>>& options,
        std::string& error);

    /**
     * Pobiera wyniki dla okien 20 i 60 świec oraz spread sygnału.
     * @param signalId Liczbowy identyfikator sygnału zapisany jako tekst.
     * @param details Otrzymuje wyniki dla obu okien z tabeli signal_potention.
     * @param error Otrzymuje opis błędu, jeśli żądanie się nie powiedzie.
     * @return true, jeśli API zwróciło poprawne szczegóły sygnału.
     */
    static bool fetchSignalPotential(
        const std::string& signalId,
        SignalPotentialDetails& details,
        std::string& error);

    /**
     * Pobiera zapisane decyzje, tryby i powody wszystkich weryfikatorów.
     * @param signalId Liczbowy identyfikator sygnału zapisany jako tekst.
     * @param verifications Otrzymuje wyniki AI w kolejności z API.
     * @param error Otrzymuje opis błędu żądania lub nieprawidłowej odpowiedzi.
     * @return true, jeśli odpowiedź API zawiera wyłącznie poprawne wyniki.
     */
    static bool fetchSignalAIVerifications(
        const std::string& signalId,
        std::vector<SignalAIVerification>& verifications,
        std::string& error);

    /**
     * Pobiera komplet szczegółów jednej transakcji (jedno żądanie do API).
     * @param transactionId Liczbowy identyfikator z tabeli transactions (tekst).
     * @param details Otrzymuje dane transakcji.
     * @param error Otrzymuje opis błędu (np. brak transakcji, błąd sieci).
     * @return true, gdy API zwróciło poprawne dane.
     */
    static bool fetchTransactionDetails(
        const std::string& transactionId,
        TransactionDetails& details,
        std::string& error);

    /**
     * Pobiera transakcje powiązane z sygnałem (relacja transactions.signal_id).
     * @param signalId Liczbowy identyfikator sygnału (tekst).
     * @param links Otrzymuje listę transakcji; pusta, gdy sygnał ich nie ma.
     * @param error Otrzymuje opis błędu.
     * @return true, gdy API zwróciło poprawną odpowiedź.
     */
    static bool fetchSignalTransactions(
        const std::string& signalId,
        std::vector<SignalTransactionLink>& links,
        std::string& error);
};
