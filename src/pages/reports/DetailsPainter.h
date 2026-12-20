#pragma once

#define WIN32_LEAN_AND_MEAN
#include <windows.h>

#include <string>
#include <vector>

#include "TransactionDetailsPage.h"

/**
 * Pojedyncza komórka tabeli lub karty: tekst, kolor i pogrubienie.
 */
struct PaintCell {
    std::wstring text;
    COLORREF color = RGB(0, 0, 0);
    bool bold = false;
};

/**
 * Para "etykieta - wartość" rysowana jako karta w siatce.
 */
struct PaintGridItem {
    std::wstring label;
    PaintCell value;
};

/**
 * Czcionki używane przy rysowaniu karty (zwalnia je właściciel).
 */
struct PaintFonts {
    HFONT regular = nullptr;
    HFONT bold = nullptr;
    HFONT title = nullptr;
    HFONT small = nullptr;
};

// Front
/**
 * Pomocnik rysowania przewijanej strony: układa elementy jeden pod drugim
 * w "współrzędnych zawartości" i przelicza je na okno z uwzględnieniem
 * przewinięcia. Zapisuje też obszary klikalne dla warstwy obsługi myszy.
 */
class DetailsPainter {
public:
    /**
     * @param deviceContext Kontekst graficzny okna.
     * @param parent Okno wyznaczające skalę elementów.
     * @param viewport Widoczny obszar zawartości (współrzędne okna).
     * @param scrollOffset Przewinięcie w pikselach (>= 0).
     * @param fonts Czcionki (nie są przejmowane).
     * @param hits Lista, do której trafiają obszary klikalne.
     */
    DetailsPainter(
        HDC deviceContext, HWND parent, RECT viewport, int scrollOffset,
        const PaintFonts& fonts,
        std::vector<TransactionDetailsHitRegion>& hits);

    /** @return Lewy brzeg zawartości (współrzędne okna). */
    int left() const;

    /** @return Szerokość zawartości w pikselach. */
    int width() const;

    /** @return Wysokość jednej linii tekstu w pikselach. */
    int lineHeight() const;

    /** @return Bieżąca pozycja pionowa względem początku zawartości. */
    int contentY() const;

    /** Przesuwa pozycję w dół o podaną liczbę pikseli. */
    void skip(int pixels);

    /** Ustawia bezwzględną pozycję pionową (względem początku zawartości). */
    void setContentY(int pixels);

    /**
     * Zawęża rysowanie do kolumny (układ dwukolumnowy).
     * @param offsetX Przesunięcie lewego brzegu kolumny względem zawartości.
     * @param columnWidth Szerokość kolumny w pikselach (> 0).
     */
    void setColumn(int offsetX, int columnWidth);

    /** Przywraca pełną szerokość zawartości. */
    void resetColumn();

    /** @return Skalowany odstęp bazowy (piksele). */
    int scaled(int baseSize) const;

    /** Rysuje tytuł sekcji z linią oddzielającą. */
    void sectionTitle(const std::wstring& title);

    /** Rysuje jedną linię tekstu (z wielokropkiem, gdy się nie mieści). */
    void textLine(const PaintCell& cell, HFONT font = nullptr);

    /**
     * Rysuje tekst zawijany. Zbyt długi tekst jest skracany do maxCharacters
     * z adnotacją, aby nie blokować rysowania ogromnymi odpowiedziami.
     */
    void wrappedText(
        const std::wstring& text, COLORREF color, int indent,
        std::size_t maxCharacters);

    /** Rysuje siatkę kart: etykieta nad wartością, kilka kolumn. */
    void grid(const std::vector<PaintGridItem>& items, int minimumCellWidth);

    /**
     * Rysuje tabelę z nagłówkiem.
     * @param headers Komórki nagłówka.
     * @param rows Wiersze (każdy ma tyle komórek co nagłówek).
     * @param weights Względne szerokości kolumn.
     */
    void table(
        const std::vector<PaintCell>& headers,
        const std::vector<std::vector<PaintCell>>& rows,
        const std::vector<int>& weights);

    /**
     * Rysuje klikalny wiersz (link lub nagłówek rozwijany) i zapisuje obszar.
     * @param text Tekst wiersza.
     * @param color Kolor tekstu.
     * @param action Nazwa akcji obsługiwanej przez stronę.
     * @param payload Dane akcji (np. ID).
     * @param indent Wcięcie w pikselach.
     */
    void clickableLine(
        const std::wstring& text, COLORREF color, bool underline,
        const std::string& action, const std::string& payload, int indent);

    /**
     * Rezerwuje prostokąt o pełnej szerokości i przesuwa pozycję w dół.
     * @param height Wysokość w pikselach.
     * @return Prostokąt we współrzędnych okna (może wychodzić poza widok).
     */
    RECT reserveBlock(int height);

    /** @return Kontekst graficzny. */
    HDC deviceContext() const;

    /** @return Czcionki. */
    const PaintFonts& fonts() const;

    /** @return Widoczny obszar zawartości. */
    const RECT& viewport() const;

private:
    HDC deviceContext_;
    HWND parent_;
    RECT viewport_;
    int scrollOffset_;
    const PaintFonts& fonts_;
    std::vector<TransactionDetailsHitRegion>& hits_;
    int contentY_ = 0;
    int lineHeight_ = 0;
    int columnOffset_ = 0;
    int columnWidth_ = 0;  // 0 = pełna szerokość
};
