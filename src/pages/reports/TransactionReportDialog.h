#pragma once

#define WIN32_LEAN_AND_MEAN
#include <windows.h>

#include <cstddef>
#include <string>
#include <vector>

#include "CandleHistoryClient.h"

/**
 * Okno konfiguracji raportu transakcji: wybór grupowania i analizowanych
 * wartości oraz eksport do PDF lub paczki ZIP dla modelu LLM.
 * Raport używa filtrów i zakresu dat z widoku Transakcje (wszystkie strony).
 */
class TransactionReportDialog {
public:
    /**
     * Pokazuje okno modalnie i wraca po jego zamknięciu.
     * @param instance Instancja aplikacji Windows.
     * @param parent Okno nadrzędne, które zostanie zablokowane na czas pracy.
     * @param baseConfig Zakres dat i filtry przejęte z widoku Transakcje.
     * @return Brak (wyniki eksportu zapisywane są do plików wybranych przez użytkownika).
     * @throws std::bad_alloc Gdy nie można przydzielić pamięci na stan okna.
     */
    static void show(
        HINSTANCE instance,
        HWND parent,
        const TransactionExportConfig& baseConfig);

private:
    /**
     * Zapamiętuje konfigurację bazową przekazaną z widoku Transakcje.
     * @param baseConfig Zakres dat i filtry raportu.
     * @throws std::bad_alloc Gdy nie można skopiować konfiguracji.
     */
    explicit TransactionReportDialog(const TransactionExportConfig& baseConfig);

    /**
     * Tworzy okno, pobiera katalog i liczności, a następnie obsługuje komunikaty.
     * @param instance Instancja aplikacji Windows.
     * @param parent Okno nadrzędne.
     * @return Brak (funkcja wraca po zamknięciu okna).
     */
    void run(HINSTANCE instance, HWND parent);

    /**
     * Procedura okna przekazująca komunikaty do instancji okna.
     * @param window Uchwyt okna.
     * @param message Kod komunikatu.
     * @param wParam Pierwszy parametr komunikatu.
     * @param lParam Drugi parametr komunikatu.
     * @return Wynik obsługi komunikatu.
     */
    static LRESULT CALLBACK windowProcedure(
        HWND window, UINT message, WPARAM wParam, LPARAM lParam);

    /**
     * Obsługuje komunikaty okna konfiguracji.
     * @param message Kod komunikatu.
     * @param wParam Pierwszy parametr komunikatu.
     * @param lParam Drugi parametr komunikatu.
     * @return Wynik obsługi komunikatu.
     */
    LRESULT handleMessage(UINT message, WPARAM wParam, LPARAM lParam);

    /**
     * Tworzy kontrolki okna i wypełnia listy pobranym katalogiem.
     * @return true, jeśli wszystkie kontrolki utworzono.
     */
    bool createControls();

    /**
     * Rysuje pozycję listy wartości w kolorze zgodnym z widokiem Transakcje.
     * @param item Opis rysowanej pozycji.
     * @return Brak (funkcja rysuje pozycję).
     */
    void drawMetricItem(const DRAWITEMSTRUCT& item) const;

    /**
     * Odczytuje wybory użytkownika i uzupełnia konfigurację eksportu.
     * @param config Otrzymuje pełną konfigurację.
     * @param error Otrzymuje opis błędnego wyboru (np. powtórzony wymiar).
     * @return true, jeśli wybór jest poprawny.
     * @throws std::bad_alloc Gdy nie można przydzielić pamięci na listy kluczy.
     */
    bool collectConfig(TransactionExportConfig& config, std::string& error) const;

    /**
     * Odświeża jednolinijkowy opis aktualnej konfiguracji raportu.
     * @return Brak (funkcja aktualizuje tekst kontrolki).
     */
    void updateSummary();

    /**
     * Pobiera plik eksportu, pyta o miejsce zapisu i zapisuje go na dysku.
     * @param llmArchive true dla paczki ZIP dla LLM, false dla raportu PDF.
     * @return Brak (wynik pokazuje w linii statusu).
     */
    void exportFile(bool llmArchive);

    /**
     * Wyświetla komunikat w linii statusu okna.
     * @param text Tekst UTF-8 komunikatu.
     * @return Brak (funkcja aktualizuje kontrolkę).
     */
    void setStatus(const std::string& text);

    TransactionExportConfig baseConfig_;
    TransactionExportCatalog catalog_;
    HWND window_ = nullptr;
    HWND groupCombos_[3]{};
    HWND metricList_ = nullptr;
    HWND reasonsCheckbox_ = nullptr;
    HWND variantChecks_[5]{};
    HWND summaryLabel_ = nullptr;
    HWND statusLabel_ = nullptr;
    HWND pdfButton_ = nullptr;
    HWND llmButton_ = nullptr;
    HFONT font_ = nullptr;
    bool running_ = true;
    std::size_t transactionCount_ = 0;
    std::size_t signalCount_ = 0;
    std::string countError_;
};
