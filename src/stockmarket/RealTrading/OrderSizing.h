#pragma once

#include <functional>
#include <string>

#include "LiveQuote.h"
#include "RealTradeProposal.h"

/**
 * Dane potrzebne do przeliczenia kwoty w PLN na wielkość zlecenia (Backend).
 */
struct SizingInput {
    // Kwota nominalna wpisana przez użytkownika, w PLN.
    double amountPln = 0.0;
    // Ile PLN kosztuje jedna jednostka waluty kontraktu (np. USD).
    double plnPerCurrencyUnit = 0.0;
    // Cena jednej jednostki instrumentu (cena wejścia).
    double price = 0.0;
    // Mnożnik kontraktu (1 dla forex i metali, np. 50 dla ES).
    double multiplier = 1.0;
    // Minimalna wielkość zlecenia i krok ilości z kontraktu IBKR.
    double minimumSize = 0.0;
    double sizeIncrement = 0.0;
    // Czy kontrakt przyjmuje ilości ułamkowe. Domyślnie nie: IBKR odrzuca
    // ułamki (kod 10318) także dla instrumentów, których krok w szczegółach
    // kontraktu wynosi np. 0,01, więc ułamki włączamy tylko świadomie.
    bool fractionalAllowed = false;
};

/**
 * Wynik przeliczenia kwoty na ilość.
 */
struct SizingResult {
    bool ok = false;
    double quantity = 0.0;
    // Wartość faktycznie zaangażowana po zaokrągleniu ilości, w PLN.
    double notionalPln = 0.0;
    // Najmniejsza kwota, za którą da się złożyć zlecenie (0 = nieznana).
    double minimumAmountPln = 0.0;
    // Polski komunikat dla użytkownika (powód odmowy albo podsumowanie).
    std::string message;
};

/**
 * Funkcja zwracająca środek kwotowania pary walutowej (np. "USD/PLN") albo 0,
 * gdy brak świeżych danych.
 */
using MidPriceLookup = std::function<double(const std::string& pair)>;

/**
 * Czyste obliczenia zleceń: wielkość pozycji, limit wejścia i kurs PLN.
 * Nie wykonuje żadnych operacji sieciowych, więc jest w pełni testowalna.
 */
class OrderSizing {
public:
    /**
     * Przelicza kwotę PLN na ilość zaokrągloną W DÓŁ do kroku ilości.
     * Kwota nigdy nie jest zwiększana automatycznie do minimum zlecenia.
     * @param input Kwota, kurs, cena i parametry kontraktu.
     * @return ok=false z opisem, gdy kwota jest za mała lub dane są błędne.
     */
    static SizingResult computeQuantity(const SizingInput& input);

    /**
     * Wylicza limit wejścia typu „marketable limit”: ask powiększony
     * (LONG) albo bid pomniejszony (SHORT) o bufor poślizgu, zaokrąglony
     * w stronę gorszą dla użytkownika do kroku ceny.
     * @param direction Kierunek transakcji.
     * @param quote Świeże kwotowanie.
     * @param bufferFraction Bufor, np. 0.001 dla 0,1%.
     * @return Cena limitu albo 0, gdy dane są nieprawidłowe.
     */
    static double computeEntryLimit(
        TradeDirection direction, const LiveQuote& quote,
        double bufferFraction);

    /**
     * Zwraca, ile PLN kosztuje jednostka waluty.
     * Obsługuje PLN, USD, EUR oraz MXN i JPY przez kurs krzyżowy z USD.
     * @param currency Kod waluty kontraktu.
     * @param mid Źródło środków kwotowań par walutowych.
     * @return Kurs albo 0, gdy waluta jest nieobsługiwana lub brak danych.
     */
    static double plnPerUnit(
        const std::string& currency, const MidPriceLookup& mid);

    /**
     * Formatuje liczbę z podaną liczbą miejsc po przecinku (do komunikatów).
     */
    static std::string formatNumber(double value, int decimals);
};
