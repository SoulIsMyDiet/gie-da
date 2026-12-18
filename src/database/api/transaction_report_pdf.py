"""Generator raportu PDF ze statystykami grup transakcji."""

# Backend
from __future__ import annotations

import io
from decimal import Decimal
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas
from reportlab.platypus import (
    KeepTogether,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from transaction_report_aggregator import GroupSummary, MetricStatistics
from transaction_report_catalog import (
    ANALYZED_METRICS,
    COLOR_ACCEPT,
    COLOR_DECLINE,
    GROUPING_DIMENSIONS,
)
from transaction_report_context import ReportContext

REGULAR_FONT = "ReportFont"
BOLD_FONT = "ReportFont-Bold"

# Pary (zwykła, pogrubiona) czcionek z polskimi znakami; pierwsza istniejąca wygrywa.
FONT_CANDIDATES = (
    (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ),
    ("C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/arialbd.ttf"),
    ("C:/Windows/Fonts/segoeui.ttf", "C:/Windows/Fonts/segoeuib.ttf"),
)

HEADER_BACKGROUND = colors.Color(230 / 255, 235 / 255, 242 / 255)
MISSING_VALUE_TEXT = "—"
SUMMARY_COLUMN_WIDTHS_MM = (62, 14, 22, 30, 30, 26, 26, 50)


class MissingReportFontError(RuntimeError):
    """Zgłaszany, gdy w systemie brakuje czcionki obsługującej polskie znaki."""


def register_report_fonts() -> None:
    """Rejestruje czcionkę z polskimi znakami używaną w całym raporcie.

    :raises MissingReportFontError: Gdy nie znaleziono żadnej czcionki z listy.
    """
    for regular_path, bold_path in FONT_CANDIDATES:
        if Path(regular_path).is_file() and Path(bold_path).is_file():
            pdfmetrics.registerFont(TTFont(REGULAR_FONT, regular_path))
            pdfmetrics.registerFont(TTFont(BOLD_FONT, bold_path))
            return
    raise MissingReportFontError(
        "Nie znaleziono czcionki z polskimi znakami (np. DejaVu Sans) "
        "potrzebnej do wygenerowania PDF."
    )


def format_number(value: Decimal | None) -> str:
    """Formatuje liczbę po polsku: spacja tysięcy i przecinek dziesiętny.

    Wartości o module co najmniej 1 mają 2 miejsca po przecinku, a mniejsze
    5 miejsc, aby nie zgubić małych spreadów i sald.

    :param value: Liczba lub None dla braku danych.
    :return: Tekst liczby albo myślnik dla braku danych (nie zero).
    """
    if value is None:
        return MISSING_VALUE_TEXT
    places = 2 if abs(value) >= 1 else 5
    text = f"{value:,.{places}f}"
    return text.replace(",", "\u00a0").replace(".", ",")


class NumberedCanvas(canvas.Canvas):
    """Płótno dopisujące na każdej stronie numer w formie "Strona X z Y"."""

    def __init__(self, *args, **kwargs) -> None:
        """Przygotowuje listę zapamiętanych stron.

        :param args: Argumenty płótna ReportLab.
        :param kwargs: Argumenty nazwane płótna ReportLab.
        """
        super().__init__(*args, **kwargs)
        self._saved_page_states: list[dict] = []

    def showPage(self) -> None:
        """Zapamiętuje stan strony, aby znać łączną liczbę stron na końcu."""
        self._saved_page_states.append(dict(self.__dict__))
        self._startPage()

    def save(self) -> None:
        """Dopisuje numery stron i zapisuje dokument."""
        total_pages = len(self._saved_page_states)
        for state in self._saved_page_states:
            self.__dict__.update(state)
            self.setFont(REGULAR_FONT, 8)
            self.setFillColor(colors.grey)
            width, _height = self._pagesize
            self.drawRightString(
                width - 12 * mm, 8 * mm,
                f"Strona {self._pageNumber} z {total_pages}",
            )
            super().showPage()
        super().save()


class TransactionReportPdfBuilder:
    """Składa dokument PDF z nagłówkiem konfiguracji i sekcjami grup."""

    def __init__(self, context: ReportContext, summaries: list[GroupSummary]) -> None:
        """Zapamiętuje konfigurację i policzone podsumowania.

        :param context: Zakres, filtry, grupowanie i wartości raportu.
        :param summaries: Podsumowania poziomów 0..N z agregatora.
        """
        self._context = context
        self._summaries = summaries
        self._styles = self._create_styles()

    @staticmethod
    def _create_styles() -> dict[str, ParagraphStyle]:
        """Tworzy style tekstu raportu.

        :return: Słownik stylów według nazwy.
        """
        base = ParagraphStyle(
            "base", fontName=REGULAR_FONT, fontSize=9, leading=12,
            alignment=TA_LEFT,
        )
        return {
            "base": base,
            "title": ParagraphStyle(
                "title", parent=base, fontName=BOLD_FONT, fontSize=18, leading=22,
                spaceAfter=6,
            ),
            "heading1": ParagraphStyle(
                "heading1", parent=base, fontName=BOLD_FONT, fontSize=14,
                leading=18, spaceBefore=10, spaceAfter=4,
            ),
            "heading2": ParagraphStyle(
                "heading2", parent=base, fontName=BOLD_FONT, fontSize=11,
                leading=14, spaceBefore=8, spaceAfter=3, leftIndent=8 * mm,
            ),
            "heading3": ParagraphStyle(
                "heading3", parent=base, fontName=BOLD_FONT, fontSize=10,
                leading=13, spaceBefore=6, spaceAfter=3, leftIndent=16 * mm,
            ),
            "cell": ParagraphStyle("cell", parent=base, fontSize=8, leading=10),
            "right": ParagraphStyle(
                "right", parent=base, fontSize=8, leading=10, alignment=2
            ),
            "note": ParagraphStyle(
                "note", parent=base, fontSize=8, textColor=colors.grey
            ),
        }

    def build(self) -> bytes:
        """Generuje dokument PDF.

        :return: Zawartość pliku PDF.
        :raises MissingReportFontError: Gdy brakuje czcionki z polskimi znakami.
        """
        register_report_fonts()
        buffer = io.BytesIO()
        document = SimpleDocTemplate(
            buffer, pagesize=landscape(A4),
            leftMargin=12 * mm, rightMargin=12 * mm,
            topMargin=12 * mm, bottomMargin=14 * mm,
            title="Raport transakcji",
        )
        story = self._build_header()
        if not self._context.group_keys:
            story.extend(self._build_group_section(self._summaries[0]))
        else:
            for top_group in self._groups_at_level(1):
                story.extend(self._build_group_tree(top_group))
        document.build(story, canvasmaker=NumberedCanvas)
        return buffer.getvalue()

    def _groups_at_level(
        self, level: int, parent_keys: tuple[str, ...] = ()
    ) -> list[GroupSummary]:
        """Wybiera grupy danego poziomu należące do wskazanego rodzica.

        :param level: Liczba kluczy w ścieżce grupy.
        :param parent_keys: Ścieżka grupy nadrzędnej.
        :return: Grupy w kolejności sortowania.
        """
        return [
            summary for summary in self._summaries
            if len(summary.keys) == level
            and summary.keys[:len(parent_keys)] == parent_keys
        ]

    def _build_header(self) -> list:
        """Buduje tytuł i tabelę z konfiguracją raportu.

        :return: Elementy strony tytułowej.
        """
        context = self._context
        overall = self._summaries[0]
        metrics = ", ".join(
            ANALYZED_METRICS[key].label for key in context.metric_keys
        ) or "brak"
        grouping = " → ".join(
            GROUPING_DIMENSIONS[key].label for key in context.group_keys
        ) or "brak grupowania"
        filters = "<br/>".join(
            escape(line) for line in context.filter_lines
        ) or "brak dodatkowych filtrów"
        rows = [
            ("Data wygenerowania", context.generated_at.strftime("%d.%m.%Y %H:%M")),
            (
                "Zakres dat sygnałów",
                f"{context.start_date.strftime('%d.%m.%Y')} – "
                f"{context.end_date.strftime('%d.%m.%Y')}",
            ),
            ("Filtry", filters),
            ("Grupowanie", escape(grouping)),
            ("Analizowane wartości", escape(metrics)),
            (
                "Liczba analizowanych rekordów",
                f"{overall.transaction_count} transakcji, "
                f"{overall.signal_count} unikalnych sygnałów",
            ),
        ]
        table = Table(
            [
                [
                    Paragraph(f"<b>{label}</b>", self._styles["cell"]),
                    Paragraph(text, self._styles["cell"]),
                ]
                for label, text in rows
            ],
            colWidths=[55 * mm, 200 * mm],
        )
        table.setStyle(TableStyle([
            ("GRID", (0, 0), (-1, -1), 0.25, colors.lightgrey),
            ("BACKGROUND", (0, 0), (0, -1), HEADER_BACKGROUND),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ]))
        note = Paragraph(
            "Brak danych (NULL) jest pokazany jako „—” i nie jest liczony jako zero. "
            "Średnia dotyczy tylko rekordów z wyliczoną wartością (kolumna N). "
            "Wartości sygnałowe są liczone po unikalnych sygnałach grupy, a "
            "transakcyjne po transakcjach. Pominięto rekordy „w toku” "
            "(bez wyliczonej wartości 20 min).",
            self._styles["note"],
        )
        return [
            Paragraph("Raport transakcji", self._styles["title"]),
            table, Spacer(1, 3 * mm), note, Spacer(1, 4 * mm),
        ]

    def _build_group_tree(self, group: GroupSummary) -> list:
        """Buduje sekcję grupy wraz z jej podgrupami (rekurencyjnie).

        :param group: Grupa, od której zaczyna się sekcja.
        :return: Elementy PDF sekcji.
        """
        elements = self._build_group_section(group)
        if len(group.keys) < len(self._context.group_keys):
            for child in self._groups_at_level(len(group.keys) + 1, group.keys):
                elements.extend(self._build_group_tree(child))
        return elements

    def _build_group_section(self, group: GroupSummary) -> list:
        """Buduje nagłówek i tabelę statystyk jednej grupy bez podziału na strony.

        :param group: Podsumowanie grupy.
        :return: Elementy PDF złączone w jeden blok.
        """
        level = len(group.keys)
        style_name = f"heading{min(max(level, 1), 3)}"
        heading = Paragraph(self._group_title(group), self._styles[style_name])
        counts = Paragraph(
            f"Transakcji: <b>{group.transaction_count}</b> · "
            f"unikalnych sygnałów: <b>{group.signal_count}</b>",
            self._styles["note"],
        )
        blocks: list = [heading, counts]
        if group.statistics:
            blocks.append(self._build_statistics_table(group))
        blocks.append(Spacer(1, 3 * mm))
        return [KeepTogether(blocks)]

    def _group_title(self, group: GroupSummary) -> str:
        """Tworzy tytuł sekcji z kolorem decyzji AI (accept/decline).

        :param group: Podsumowanie grupy.
        :return: Tekst z prostym znacznikowaniem Paragraph.
        """
        if not group.keys:
            return "Wszystkie rekordy"
        dimension = GROUPING_DIMENSIONS[self._context.group_keys[len(group.keys) - 1]]
        value = escape(group.keys[-1])
        color = {"accept": COLOR_ACCEPT, "decline": COLOR_DECLINE}.get(
            group.keys[-1].lower()
        )
        if dimension.key == "ai_decision" and color:
            value = f'<font color="{color}">{value.upper()}</font>'
        prefix = "Razem – " if len(group.keys) < len(self._context.group_keys) else ""
        return f"{prefix}{escape(dimension.label)}: {value}"

    def _build_statistics_table(self, group: GroupSummary) -> Table:
        """Buduje tabelę statystyk wybranych wartości dla grupy.

        :param group: Podsumowanie grupy.
        :return: Tabela z powtarzanym nagłówkiem.
        """
        header = ["Wartość", "N", "Brak danych", "Średnia", "Suma", "Min", "Max",
                  "Dodatnie / zero / ujemne"]
        rows = [[Paragraph(f"<b>{title}</b>", self._styles["cell"]) for title in header]]
        for metric_key, stats in group.statistics.items():
            rows.append(self._statistics_row(metric_key, stats))
        table = Table(
            rows, colWidths=[width * mm for width in SUMMARY_COLUMN_WIDTHS_MM],
            repeatRows=1,
        )
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), HEADER_BACKGROUND),
            ("GRID", (0, 0), (-1, -1), 0.25, colors.lightgrey),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ]))
        return table

    def _statistics_row(self, metric_key: str, stats: MetricStatistics) -> list:
        """Tworzy wiersz tabeli dla jednej wartości w kolorze z aplikacji.

        :param metric_key: Klucz analizowanej wartości.
        :param stats: Statystyki wartości w grupie.
        :return: Komórki wiersza.
        """
        metric = ANALYZED_METRICS[metric_key]

        def colored(text: str) -> Paragraph:
            """Opakowuje tekst kolorem wartości; kolor niesie rodzaj metryki."""
            return Paragraph(
                f'<font color="{metric.color}"><b>{escape(text)}</b></font>',
                self._styles["right"],
            )

        return [
            Paragraph(
                f'<font color="{metric.color}"><b>{escape(metric.label)}</b></font>',
                self._styles["cell"],
            ),
            Paragraph(str(stats.value_count), self._styles["right"]),
            Paragraph(str(stats.null_count), self._styles["right"]),
            colored(format_number(stats.mean)),
            colored(format_number(stats.total)),
            colored(format_number(stats.minimum)),
            colored(format_number(stats.maximum)),
            Paragraph(
                f"{stats.positive_count} / {stats.zero_count} / {stats.negative_count}",
                self._styles["right"],
            ),
        ]
