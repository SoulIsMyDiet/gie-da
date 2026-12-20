#include "TransactionDetailsSections.h"

#include <algorithm>
#include <string>

#include "TransactionChartRenderer.h"
#include "TransactionDetailsFormatter.h"

namespace {

namespace Fmt = TransactionDetailsFormatter;

constexpr COLORREF positiveColor = RGB(0, 128, 0);
constexpr COLORREF negativeColor = RGB(200, 0, 0);
constexpr COLORREF neutralColor = RGB(0, 0, 0);
constexpr COLORREF mutedColor = RGB(110, 110, 110);
constexpr COLORREF linkColor = RGB(0, 0, 255);
constexpr COLORREF color20Minutes = RGB(0, 191, 255);
constexpr COLORREF color60Minutes = RGB(0, 31, 63);
constexpr std::size_t maxLongTextCharacters = 6000;

/**
 * Konwertuje tekst UTF-8 na UTF-16.
 * @param text Tekst z API.
 */
std::wstring widen(const std::string& text) {
    if (text.empty()) {
        return {};
    }
    const int length = MultiByteToWideChar(
        CP_UTF8, 0, text.data(), static_cast<int>(text.size()), nullptr, 0);
    if (length <= 0) {
        return L"?";
    }
    std::wstring result(static_cast<std::size_t>(length), L'\0');
    MultiByteToWideChar(
        CP_UTF8, 0, text.data(), static_cast<int>(text.size()), result.data(),
        length);
    return result;
}

/** Komórka z tekstem; pusta wartość jest pokazywana jako "brak" (szary). */
PaintCell plainCell(const std::string& value, bool bold = false) {
    if (value.empty()) {
        return {L"brak", mutedColor, false};
    }
    return {widen(value), neutralColor, bold};
}

/** Komórka kolorowana znakiem liczby (zielony/czerwony/neutralny). */
PaintCell resultCell(const std::string& value, bool bold = true) {
    switch (Fmt::toneOf(value)) {
        case ValueTone::Positive:
            return {widen(value), positiveColor, bold};
        case ValueTone::Negative:
            return {widen(value), negativeColor, bold};
        case ValueTone::Neutral:
            return {widen(value), neutralColor, bold};
        default:
            return plainCell(value);
    }
}

/** Komórka z wartością ze stałym kolorem (np. 20/60 minut); "brak" gdy pusta. */
PaintCell coloredCell(const std::string& value, COLORREF color) {
    if (value.empty()) {
        return {L"brak", mutedColor, false};
    }
    return {widen(value), color, true};
}

/** Czy nagłówek sekcji jest rozwinięty. */
bool isExpanded(const std::set<std::string>& expanded, const std::string& key) {
    return expanded.find(key) != expanded.end();
}

/** Rysuje rozwijany nagłówek ("[+]" / "[-]") i zwraca stan rozwinięcia. */
bool drawToggle(
    DetailsPainter& painter, const std::set<std::string>& expanded,
    const std::string& key, const std::wstring& title) {
    const bool open = isExpanded(expanded, key);
    painter.clickableLine(
        (open ? L"[-] " : L"[+] ") + title, linkColor, false, "toggle", key, 0);
    return open;
}

/** Skraca identyfikator czasu: tekst API jest pokazywany bez zmian. */
std::string orMissing(const std::string& value) {
    return Fmt::displayValue(value);
}

}  // namespace

namespace TransactionDetailsSections {

void drawHeader(DetailsPainter& painter, const TransactionDetails& details) {
    const std::string result = details.value("saldo");
    const std::string closePrice = details.value("derived_close_price");
    painter.textLine(
        {L"Transakcja #" + widen(details.value("transaction_id")),
         neutralColor, true},
        painter.fonts().title);
    painter.skip(painter.scaled(4));

    const std::string signalId = details.value("signal_id");
    if (!signalId.empty()) {
        painter.clickableLine(
            L"Sygnał źródłowy: #" + widen(signalId) + L" (otwórz szczegóły)",
            linkColor, true, "open_signal", signalId, 0);
        painter.skip(painter.scaled(4));
    }

    painter.grid(
        {{L"Wynik transakcji (saldo)", resultCell(result)},
         {L"Wartość na 100 zł", resultCell(details.value("deal_100zl"))},
         {L"Cena wejścia", plainCell(details.value("open_price"), true)},
         {L"Cena zamknięcia (wyliczona)", plainCell(closePrice, true)},
         {L"Take Profit", {widen(orMissing(details.value("take_profit"))),
                            details.has("take_profit") ? positiveColor
                                                       : mutedColor, true}},
         {L"Stop Loss", {widen(orMissing(details.value("stop_loss"))),
                          details.has("stop_loss") ? negativeColor
                                                   : mutedColor, true}}},
        painter.scaled(130));
    painter.skip(painter.scaled(4));
    painter.grid(
        {{L"Instrument", plainCell(details.value("product"), true)},
         {L"Kierunek",
          plainCell(Fmt::directionLabel(details.value("direction")), true)},
         {L"Algorytm", plainCell(details.value("algorithm_name"))},
         {L"Status",
          plainCell(Fmt::statusLabel(details.value("status")), true)},
         {L"Utworzono (sygnał)", plainCell(details.value("signal_datetime"))},
         {L"Wejście", plainCell(details.value("opened_text"))},
         {L"Zakończenie", plainCell(details.value("closed_text"))},
         {L"Przyczyna zakończenia",
          plainCell(Fmt::exitReasonLabel(details.value("derived_exit_reason")))}},
        painter.scaled(130));
}

void drawChart(
    DetailsPainter& painter, const TransactionDetails& details,
    int chartHeight) {
    painter.sectionTitle(L"Wykres przebiegu transakcji");
    TransactionChartRenderer::draw(
        painter, details, painter.scaled(chartHeight));
    painter.skip(painter.scaled(3));

    std::size_t withBidAsk = 0;
    for (const TransactionCandle& candle : details.candles) {
        if (!candle.bid.empty() && !candle.ask.empty()) {
            ++withBidAsk;
        }
    }
    std::wstring note = L"Źródło: " +
        widen(orMissing(details.value("candle_source"))) +
        L"; świece M1 OHLC (czas UTC), liczba świec: " +
        std::to_wstring(details.candles.size()) +
        L". Świece z zapisanym Bid/Ask: " + std::to_wstring(withBidAsk) +
        L" (Bid/Ask nie jest tym samym co OHLC, więc nie jest rysowany).";
    painter.wrappedText(note, mutedColor, 0, maxLongTextCharacters);
}

void drawParameters(
    DetailsPainter& painter, const TransactionDetails& details) {
    painter.sectionTitle(L"Parametry transakcji i TP/SL");
    const std::string unit = details.value("distance_unit");
    const auto withUnit = [&](const std::string& value) {
        return value.empty() || unit.empty() ? value : value + " " + unit;
    };
    const auto candles = [](const std::string& value) {
        return value.empty() ? value : value + " świec M1";
    };
    painter.grid(
        {{L"Odległość wejście–TP", plainCell(withUnit(details.value("distance_tp")))},
         {L"Odległość wejście–SL", plainCell(withUnit(details.value("distance_sl")))},
         {L"Odległość TP–SL", plainCell(withUnit(details.value("distance_tp_sl")))},
         {L"Spread (zapisany)", plainCell(details.value("true_spread"))},
         {L"Potencjalny zysk", resultCell(details.value("potential_profit"))},
         {L"Potencjalny zysk (100 zł)", resultCell(details.value("potential_profit_100zl"))},
         {L"Potencjalna strata", resultCell(details.value("potential_loss"))},
         {L"Potencjalna strata (100 zł)", resultCell(details.value("potential_loss_100zl"))},
         {L"Rzeczywisty wynik (saldo)", resultCell(details.value("saldo"))},
         {L"Czas do wejścia", plainCell(candles(details.value("time_to_open_candles")))},
         {L"Czas do TP/SL", plainCell(candles(details.value("time_to_close_candles")))},
         {L"Tryb", plainCell(details.value("mode"))},
         {L"Weryfikator", plainCell(details.value("verifier_id"))}},
        painter.scaled(130));
    if (unit.empty()) {
        painter.textLine(
            {L"Brak przelicznika jednostek dla tego instrumentu – odległości "
             L"nie są pokazywane.", mutedColor, false});
    }
}

void drawSignal(
    DetailsPainter& painter, const TransactionDetails& details,
    const std::set<std::string>& expanded) {
    painter.sectionTitle(L"Sygnał źródłowy");
    const std::string signalId = details.value("signal_id");
    if (!signalId.empty()) {
        painter.clickableLine(
            L"Sygnał #" + widen(signalId) + L" – pełne szczegóły",
            linkColor, true, "open_signal", signalId, 0);
    }
    painter.grid(
        {{L"Kierunek sygnału",
          plainCell(Fmt::directionLabel(details.value("signal_direction")))},
         {L"Cena sygnału", plainCell(details.value("signal_price"))},
         {L"Cena zamknięcia świecy sygnału", plainCell(details.value("signal_close_text"))},
         {L"Liczba świec sygnału", plainCell(details.value("signal_candles_count"))},
         {L"Decyzja AI zapisana przy sygnale", plainCell(details.value("signal_ai_decision"))}},
        painter.scaled(130));

    if (details.has("signal_parameters") &&
        drawToggle(painter, expanded, "params", L"Parametry wskaźników (JSON)")) {
        painter.wrappedText(
            widen(details.value("signal_parameters")), neutralColor,
            painter.scaled(14), maxLongTextCharacters);
    }
    if (details.has("algorithm_prompt") &&
        drawToggle(painter, expanded, "prompt",
                   L"Prompt algorytmu (aktualna wersja z bazy)")) {
        painter.wrappedText(
            widen(details.value("algorithm_prompt")), neutralColor,
            painter.scaled(14), maxLongTextCharacters);
    }

    if (details.siblings.size() > 1) {
        painter.skip(painter.scaled(4));
        painter.textLine({L"Wszystkie transakcje tego sygnału:", neutralColor, true});
        for (const TransactionSiblingRow& sibling : details.siblings) {
            const std::wstring text = L"Transakcja #" +
                widen(sibling.transactionId) + L" – " +
                widen(orMissing(sibling.verifierId)) + L", " +
                widen(Fmt::directionLabel(sibling.direction)) + L", " +
                widen(Fmt::statusLabel(sibling.status)) +
                (sibling.isCurrent ? L" (ta)" : L"");
            if (sibling.isCurrent) {
                painter.textLine({text, neutralColor, true});
            } else {
                painter.clickableLine(
                    text, linkColor, true, "open_transaction",
                    sibling.transactionId, painter.scaled(10));
            }
        }
    }
}

void drawAIVerification(
    DetailsPainter& painter, const TransactionDetails& details,
    const std::set<std::string>& expanded) {
    painter.sectionTitle(L"Weryfikacja AI");
    if (details.aiDecisions.empty()) {
        painter.textLine({L"Brak zapisanych decyzji AI dla tego sygnału.", mutedColor, false});
    }
    for (std::size_t index = 0; index < details.aiDecisions.size(); ++index) {
        const TransactionAIDecision& decision = details.aiDecisions[index];
        const std::string decisionText = Fmt::decisionLabel(decision.decision);
        std::wstring title = widen(orMissing(decision.providerId)) + L" / " +
            widen(orMissing(decision.modelId)) + L" – " + widen(decisionText) +
            L" – " + widen(orMissing(decision.verifiedAtText));
        if (decision.usedByThisTransaction) {
            title += L"  [UŻYTA W TEJ TRANSAKCJI]";
        }
        const std::string key = "ai:" + std::to_string(index);
        const bool open = isExpanded(expanded, key);
        const COLORREF color = decisionText == "ACCEPT" ? positiveColor
            : decisionText == "DECLINE"                 ? negativeColor
                                                        : neutralColor;
        painter.clickableLine(
            (open ? L"[-] " : L"[+] ") + title, color,
            decision.usedByThisTransaction, "toggle", key, 0);
        if (!open) {
            continue;
        }
        const int indent = painter.scaled(14);
        painter.grid(
            {{L"Wersja promptu", plainCell(decision.promptVersion)},
             {L"Wersja decyzji", plainCell(decision.version)},
             {L"Cena wejścia (AI)", plainCell(decision.openPrice)},
             {L"TP (AI)", plainCell(decision.takeProfit)},
             {L"SL (AI)", plainCell(decision.stopLoss)},
             {L"Kierunek (AI)", plainCell(Fmt::directionLabel(decision.direction))},
             {L"Tryb", plainCell(decision.mode)},
             {L"Punkty", plainCell(decision.points)},
             {L"Transakcja", plainCell(decision.transactionId)}},
            painter.scaled(130));
        painter.textLine({L"Argumentacja AI:", neutralColor, true});
        painter.wrappedText(
            decision.reason.empty() ? L"brak" : widen(decision.reason),
            neutralColor, indent, maxLongTextCharacters);
        if (!decision.afterTransactionMessage.empty()) {
            painter.textLine({L"Komentarz po transakcji:", neutralColor, true});
            painter.wrappedText(
                widen(decision.afterTransactionMessage), neutralColor, indent,
                maxLongTextCharacters);
        }
        painter.textLine({L"Pełna odpowiedź AI:", neutralColor, true});
        painter.wrappedText(
            decision.fullResponse.empty() ? L"brak" : widen(decision.fullResponse),
            neutralColor, indent, maxLongTextCharacters);
        painter.skip(painter.scaled(4));
    }

    if (!details.attempts.empty()) {
        painter.skip(painter.scaled(6));
        painter.textLine({L"Próby weryfikacji (w tym nieudane):", neutralColor, true});
        std::vector<std::vector<PaintCell>> rows;
        for (const TransactionVerificationAttempt& attempt : details.attempts) {
            rows.push_back(
                {plainCell(attempt.attemptNumber), plainCell(attempt.providerId),
                 plainCell(attempt.modelId), plainCell(attempt.status),
                 plainCell(attempt.errorType), plainCell(attempt.errorMessage),
                 plainCell(attempt.startedAtText)});
        }
        painter.table(
            {{L"Nr", neutralColor, true}, {L"Provider", neutralColor, true},
             {L"Model", neutralColor, true}, {L"Status", neutralColor, true},
             {L"Typ błędu", neutralColor, true}, {L"Komunikat", neutralColor, true},
             {L"Start", neutralColor, true}},
            rows, {3, 6, 8, 6, 6, 12, 8});
    }
    if (details.has("job_status") || details.has("job_last_error")) {
        painter.textLine(
            {L"Zadanie weryfikacji: " + widen(orMissing(details.value("job_status"))) +
                 L" (provider: " + widen(orMissing(details.value("job_provider"))) +
                 L")",
             neutralColor, false});
        if (details.has("job_last_error")) {
            painter.wrappedText(
                L"Ostatni błąd: " + widen(details.value("job_last_error")),
                negativeColor, 0, maxLongTextCharacters);
        }
    }
}

void drawPotential(
    DetailsPainter& painter, const TransactionDetails& details) {
    painter.sectionTitle(L"Statystyki i potencjał sygnału");
    if (!details.has("pot_calculated")) {
        painter.textLine({L"Brak policzonego potencjału dla tego sygnału.", mutedColor, false});
        return;
    }
    const std::vector<PaintCell> headers{
        {L"Metryka", neutralColor, true},
        {L"20 minut", color20Minutes, true},
        {L"60 minut", color60Minutes, true}};
    const auto row = [&](const wchar_t* label, const std::string& key) {
        return std::vector<PaintCell>{
            {label, neutralColor, false},
            coloredCell(details.value(key + "_20"), color20Minutes),
            coloredCell(details.value(key + "_60"), color60Minutes)};
    };
    painter.table(
        headers,
        {row(L"Najwyższe saldo sygnału", "pot_saldo"),
         row(L"Średnie saldo sygnału", "pot_average"),
         row(L"Która minuta (najlepsza świeca)", "pot_best_candle"),
         row(L"Najwyższa wartość na 100 zł", "pot_deal")},
        {6, 3, 3});
    painter.textLine(
        {L"Średni spread: " + widen(orMissing(details.value("pot_average_spread"))) +
             L"; policzono: " + widen(orMissing(details.value("pot_calculated"))),
         mutedColor, false});
}

void drawVariants(
    DetailsPainter& painter, const TransactionDetails& details) {
    painter.sectionTitle(L"Warianty TP/SL");
    if (details.variants.empty()) {
        painter.textLine(
            {L"Brak zapisanych wariantów TP/SL dla tej transakcji.", mutedColor, false});
        return;
    }
    std::vector<std::vector<PaintCell>> rows;
    for (const TransactionVariantRow& variant : details.variants) {
        rows.push_back(
            {plainCell(variant.label, true), plainCell(variant.takeProfit),
             plainCell(variant.stopLoss), plainCell(Fmt::statusLabel(variant.status)),
             plainCell(Fmt::exitReasonLabel(variant.exitReason)),
             resultCell(variant.saldo, false), resultCell(variant.deal100, false),
             plainCell(variant.candlesToClose), plainCell(variant.closedAtText)});
    }
    painter.table(
        {{L"Wariant", neutralColor, true}, {L"TP", neutralColor, true},
         {L"SL", neutralColor, true}, {L"Status", neutralColor, true},
         {L"Zakończenie", neutralColor, true}, {L"Saldo", neutralColor, true},
         {L"100 zł", neutralColor, true}, {L"Świece", neutralColor, true},
         {L"Czas zamknięcia", neutralColor, true}},
        rows, {9, 5, 5, 6, 6, 5, 5, 4, 8});
}

void drawTechnical(
    DetailsPainter& painter, const TransactionDetails& details,
    const std::set<std::string>& expanded) {
    painter.sectionTitle(L"Dane techniczne i historia");
    if (!drawToggle(painter, expanded, "tech", L"Pokaż wszystkie dane techniczne")) {
        return;
    }
    for (const auto& [key, value] : details.values) {
        if (key == "algorithm_prompt" || key == "signal_parameters") {
            continue;
        }
        painter.textLine(
            {widen(key) + L": " + (value.empty() ? L"brak" : widen(value)),
             value.empty() ? mutedColor : neutralColor, false});
    }
    painter.textLine(
        {L"Liczba świec M1 w oknie wykresu: " + std::to_wstring(details.candles.size()),
         neutralColor, false});
}

}  // namespace TransactionDetailsSections
