#!/usr/bin/env python3
"""
Backend
Algorytm sygnałów mikrotransakcji dla EURUSD z dwoma setupami:
1. TREND_PULLBACK - dla rynków trendowych (ER >= 0.30)
2. RANGE_REVERSION - dla rynków bocznych (ER <= 0.20)

Uruchamianie:
    python EURUSDStrategyV1.py [--loop]

--loop: czeka na nową świecę w bazie i wtedy oblicza sygnał
"""

import sys
import json
import logging
import argparse
import time
from datetime import datetime, timedelta, timezone
from typing import Optional, List, Dict, Tuple
from decimal import Decimal

try:
    from zoneinfo import ZoneInfo
except ImportError:
    from backports.zoneinfo import ZoneInfo

# Importy lokalne (wszystkie w tym samym folderze)
try:
    from .config import (
        INSTRUMENT,
        PIP,
        MIN_CANDLE_HISTORY,
        MAX_STALE_DATA_MINUTES,
        STRATEGY_NAME,
        COOLDOWN_MINUTES,
        EMA_SHORT,
        EMA_MEDIUM,
        EMA_LONG,
        RSI_PERIOD,
        ATR_PERIOD,
        BB_PERIOD,
        BB_STD_DEV,
        EFFICIENCY_RATIO_PERIOD,
        EMA_5M,
        SL_MULTIPLIER,
        TP_MULTIPLIER,
        MIN_TP_PIPS,
        MAX_HOLD_MINUTES,
        TREND_PULLBACK_ER_MIN,
        RANGE_REVERSION_ER_MAX,
        REGIME_UNCERTAIN_ZONE,
        MIN_SCORE,
        UTC_TIMEZONE,
        WARSAW_TIMEZONE,
        PRIME_SESSION_START_UTC,
        PRIME_SESSION_END_UTC,
    )
    from .indicators import (
        ExponentialMovingAverage,
        WilderRelativeStrengthIndex,
        WilderAverageTrueRange,
        SimpleMovingAverage,
        BollingerBands,
        KaufmanEfficiencyRatio,
        VolumeWeightedAveragePrice,
        Candle5mAggregator,
    )
    from .signal_logic import (
        SessionFilter,
        VolatilityFilter,
        DataAnomalyFilter,
        TrendPullbackSetup,
        RangeReversionSetup,
        calculate_risk_reward,
    )
    from .storage import CandleDatabase
    from .sound import play_signal_confirmation, play_error_alert
except ImportError:
    from config import (
        INSTRUMENT,
        PIP,
        MIN_CANDLE_HISTORY,
        MAX_STALE_DATA_MINUTES,
        STRATEGY_NAME,
        COOLDOWN_MINUTES,
        EMA_SHORT,
        EMA_MEDIUM,
        EMA_LONG,
        RSI_PERIOD,
        ATR_PERIOD,
        BB_PERIOD,
        BB_STD_DEV,
        EFFICIENCY_RATIO_PERIOD,
        EMA_5M,
        SL_MULTIPLIER,
        TP_MULTIPLIER,
        MIN_TP_PIPS,
        MAX_HOLD_MINUTES,
        TREND_PULLBACK_ER_MIN,
        RANGE_REVERSION_ER_MAX,
        REGIME_UNCERTAIN_ZONE,
        MIN_SCORE,
        UTC_TIMEZONE,
        WARSAW_TIMEZONE,
        PRIME_SESSION_START_UTC,
        PRIME_SESSION_END_UTC,
    )
    from indicators import (
        ExponentialMovingAverage,
        WilderRelativeStrengthIndex,
        WilderAverageTrueRange,
        SimpleMovingAverage,
        BollingerBands,
        KaufmanEfficiencyRatio,
        VolumeWeightedAveragePrice,
        Candle5mAggregator,
    )
    from signal_logic import (
        SessionFilter,
        VolatilityFilter,
        DataAnomalyFilter,
        TrendPullbackSetup,
        RangeReversionSetup,
        calculate_risk_reward,
    )
    from storage import CandleDatabase
    from sound import play_signal_confirmation, play_error_alert

# Logging
logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] %(name)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S&P500",
)
logger = logging.getLogger(__name__)

# Backend: krótki opis reguł strategii do wykorzystania przez przyszły walidator.
STRATEGY_CONTEXT = (
    "Instrument EUR/USD; decyzja po zamknięciu M1 z potwierdzeniem M5. "
    "LONG: wzrostowy układ EMA9/21/55 na M1 i EMA20 M5, cofnięcie z odbiciem RSI "
    "(ER >= 0.30); w konsolidacji (ER <= 0.20) odbicie od dolnego pasma Bollingera, "
    "wyprzedanie RSI i powrót ceny ku VWAP. SHORT stosuje warunki lustrzane. "
    "NONE, gdy brak setupu albo nie przejdą filtry danych, czasu lub ryzyka."
)

#sam skrypt napisany za pomoca calude sonnet 5.5 w przciwienstwie do reszty kodu napisanego prze chat gpt6 luna
# pisze program w c++ słuzący do zapisywania momentów (sygnałow) swiadczacych o tym że wlansie jest dobry moment na dokonanie mikrotransakcji. Przez mikrotranskacje rozumiem wykonia operacji typu long/short i sfinalizowanie tej transkacji w ciagu max 20 minut.

# do tego celu sciagam z api giełdy swiece 1 minutowe co minute i zapisuje je w bazie. Nie mam tam niestety wglądu do aktualnego spreada(ani bid ani ask) wiec muszą mi wystarczyc pozostale paramtery.

# Wymysl prosze optymalny algorytm do znadowanie takich sygnałów ze teraz jeste czas na dokonanie transkacji i sam algorytm ma być z kolei napisany w pythonie.

# Chciałbym aby ten algorytm działał dobzre na instrumencie xxx i chcilabym aby ten algorytm byl dedykowany dla tego instrumentu

# Algorytm ten ma zwracać jsona z parametrami zawieracjaego nazwe instrumentu(w tym prypadku EURUSD), aktualna cene instrumentu(tu pewnie bedzie to cena zamkniecia ostatniej swiecy), aktualny czas(timestamp), rodzaj transakcji (u mnie nazwa tego parametru to "signal" o wartosci 'LONG' albo 'SHORT' [lub 'NONE' - ale tylko dla testów w sumie])  oraz te paramtry na podstawie których algorytm wyliczy czy to dobry moment na transakcje krótkoterminową

# Każdy sygnał ma zostać zapisany do bazy danych do tablicy signals. Jesli copilot nie wie jak to niech dopyta o sczegóły.

# Przy kazdym zapisie progam ma wydac sygnał dzwiekowy składajacy sie z 2 pyknięć.

# Główny plik wykonujacy algorytm ma sie nazywac EURUSDStrategyV1 a wszytkie pliki zwiazane z tym algorytmem maja sie znalesc w folderze src/alghorithms/Claude-sonnet55/EURUSD

# Wyniki NONE są diagnostyczne; do tabeli signals zapisujemy tylko LONG i SHORT.

# Do napisania kodu uzywam copilota, ale Ciebie poprosze o przygotowanie instrukcji dla copilota aby taki algorytm napisał.

# przygotuj mi tez tresc audytu zeby sie upewniec czy na pewno dobrze zaimplmentowal algorytm
class EURUSDStrategyV1:
    """Backend - Główny algorytm generujący sygnały mikrotransakcji."""

    def __init__(self):
        """Inicjalizuje wskaźniki i bazę danych."""
        self.db = CandleDatabase()

        # Wskaźniki 1M
        self.ema9 = ExponentialMovingAverage(EMA_SHORT)
        self.ema21 = ExponentialMovingAverage(EMA_MEDIUM)
        self.ema55 = ExponentialMovingAverage(EMA_LONG)
        self.rsi5 = WilderRelativeStrengthIndex(RSI_PERIOD)
        self.atr14 = WilderAverageTrueRange(ATR_PERIOD)
        self.bb20 = BollingerBands(BB_PERIOD, BB_STD_DEV)
        self.er30 = KaufmanEfficiencyRatio(EFFICIENCY_RATIO_PERIOD)
        self.volume_sma = SimpleMovingAverage(20)
        self.atr_median = SimpleMovingAverage(200)

        # Wskaźniki 5M
        self.ema20_5m = ExponentialMovingAverage(EMA_5M)
        self.aggregator_5m = Candle5mAggregator()

        # VWAP
        self.vwap = VolumeWeightedAveragePrice()

        # Historia dla analizy nachyleń
        self.ema9_history: List[float] = []
        self.ema21_history: List[float] = []
        self.ema55_history: List[float] = []
        self.rsi5_history: List[float] = []
        self.close_history: List[float] = []
        self.ema20_5m_history: List[float] = []  # Historia EMA 5M dla obliczenia nachylenia

        # Ostatni sygnał i cooldown
        self.last_signal_time: Optional[datetime] = None
        self.last_signal_direction: Optional[str] = None

    def warm_up(self, candles: List[Dict]) -> None:
        """Backend - Ładuje historię świec do wskaźników."""
        logger.info(f"Ładuję {len(candles)} świec do wskaźników...")

        for candle in candles:
            close = candle["close"]
            high = candle["high"]
            low = candle["low"]
            volume = candle.get("volume")

            # Wskaźniki 1M
            self.ema9.add(close)
            self.ema21.add(close)
            self.ema55.add(close)
            self.rsi5.add(close)
            self.atr14.add(high, low, close)
            self.bb20.add(close)
            self.er30.add(close)
            if volume is not None and volume > 0:
                self.volume_sma.add(volume)
            self.atr_median.add(self.atr14.value() if self.atr14.value() else 0)

            # VWAP (tutaj byś potrzebował timestamp, używam dummy)
            self.vwap.add(candle.get("datetime_utc"), high, low, close, volume)

            # Agregacja 5M i EMA20_5m
            completed_5m = self.aggregator_5m.add_candle(candle)
            if completed_5m:
                # Oblicz EMA na kompletnej świecy 5M
                ema_5m = self.ema20_5m.add(completed_5m["close"])
                if ema_5m:
                    self.ema20_5m_history.append(ema_5m)

            # Historia
            if self.ema9.value():
                self.ema9_history.append(self.ema9.value())
            if self.ema21.value():
                self.ema21_history.append(self.ema21.value())
            if self.ema55.value():
                self.ema55_history.append(self.ema55.value())
            if self.rsi5.value():
                self.rsi5_history.append(self.rsi5.value())
            self.close_history.append(close)

        logger.info("Wskaźniki załadowane pomyślnie.")

    def _is_candle_forming(
        self, last_timestamp: datetime, now: Optional[datetime] = None
    ) -> bool:
        """
        Backend
        Sprawdza czy ostatnia świeca w bazie jest jeszcze formowana.
        Świeca jest zamknięta jeśli: last_timestamp + 1 minuta <= teraz

        Args:
            last_timestamp: Czas otwarcia ocenianej świecy.
            now: Opcjonalny czas odniesienia; czas bez strefy jest traktowany jako UTC.

        Returns:
            True, jeśli świeca nadal się formuje; w przeciwnym razie False.
        """
        if not last_timestamp:
            return True  # Brak danych - załóż że formuje się

        current_time = now or datetime.now(UTC_TIMEZONE)
        if current_time.tzinfo is None:
            current_time = current_time.replace(tzinfo=UTC_TIMEZONE)
        else:
            current_time = current_time.astimezone(UTC_TIMEZONE)
        # Świeca 1M zamyka się dokładnie 1 minutę po jej timestamp (opening time)
        closing_time = last_timestamp + timedelta(minutes=1)

        # Jeśli teraz jest przed zamknięciem świecy, to jeszcze się formuje
        is_forming = current_time < closing_time
        
        if is_forming:
            time_until_close = (closing_time - current_time).total_seconds()
            logger.debug(f"Świeca w formowaniu ({time_until_close:.1f}s do zamknięcia)")
        
        return is_forming

    def generate_signal(
        self, candles: List[Dict], now: Optional[datetime] = None
    ) -> Dict:
        """
        Backend
        Główna funkcja generująca sygnał. Zwraca słownik JSON z wynikiem.

        Args:
            candles: Świece M1 uporządkowane od najstarszej do najnowszej.
            now: Opcjonalny czas oceny; czas bez strefy jest traktowany jako UTC.

        Returns:
            Wynik zawierający sygnał, cenę, powody i parametry setupu.
        """
        # Walidacja danych
        if len(candles) < MIN_CANDLE_HISTORY:
            logger.warning(f"Za mało świec ({len(candles)} < {MIN_CANDLE_HISTORY})")
            return self._format_signal("NONE", None, 0, [], ["insufficient_history"])

        # Pobierz ostatnią świecę
        last_candle = candles[-1]
        last_close = last_candle["close"]
        last_timestamp = last_candle.get("datetime_utc")

        if not last_timestamp:
            return self._format_signal("NONE", None, 0, [], ["no_timestamp"])

        # Sprawdzenie stalości danych
        if isinstance(last_timestamp, str):
            last_timestamp = datetime.fromisoformat(last_timestamp.replace("Z", "+00:00"))
        if last_timestamp.tzinfo is None:
            last_timestamp = last_timestamp.replace(tzinfo=UTC_TIMEZONE)

        reference_time = now or datetime.now(UTC_TIMEZONE)
        if reference_time.tzinfo is None:
            reference_time = reference_time.replace(tzinfo=UTC_TIMEZONE)
        else:
            reference_time = reference_time.astimezone(UTC_TIMEZONE)
        time_since_candle = (
            reference_time - last_timestamp
        ).total_seconds() / 60
        if time_since_candle > MAX_STALE_DATA_MINUTES:
            logger.warning(f"Stale data ({time_since_candle:.1f} minut temu)")
            return self._format_signal("NONE", None, 0, [], ["stale_data"])

        # Check: Świeca nie jest w formowaniu (musimy czekać na zamknięcie)
        if self._is_candle_forming(last_timestamp, reference_time):
            logger.debug("Ostatnia świeca jeszcze się formuje - pominięcie")
            return self._format_signal("NONE", None, 0, [], ["formulating_candle"])

        # Aktualizuj wskaźniki
        try:
            self._update_indicators(candles)
        except Exception:
            logger.exception("Błąd podczas aktualizacji wskaźników EUR/USD.")
            raise

        # Zbierz wszystkie wskaźniki
        indicators = self._collect_indicators(last_candle)

        # Hard filters
        blocked_by = []

        # Filter 1: Sesja + cooldown
        session_ok, session_blocked = SessionFilter.check_session(
            last_timestamp,
            last_signal_time=self.last_signal_time,
            cooldown_minutes=COOLDOWN_MINUTES,
        )
        if not session_ok:
            blocked_by.extend(session_blocked)

        if blocked_by:
            logger.info(f"Sygnał NONE (sesja): {blocked_by}")
            return self._format_signal("NONE", None, 0, [], blocked_by)

        # Filter 2: Zmienność
        atr_pips = indicators.get("atr_pips", 0)
        atr_ratio = indicators.get("atr_ratio", 0)
        atr_ok, atr_blocked = VolatilityFilter.check_atr(atr_pips, atr_ratio)
        if not atr_ok:
            blocked_by.extend(atr_blocked)
            logger.info(f"Sygnał NONE (ATR): {blocked_by}")
            return self._format_signal("NONE", None, 0, [], blocked_by)

        # Filter 3: Cost filter
        cost_ok, cost_blocked = VolatilityFilter.check_cost_filter(atr_pips)
        if not cost_ok:
            blocked_by.extend(cost_blocked)
            logger.info(f"Sygnał NONE (cost): {blocked_by}")
            return self._format_signal("NONE", None, 0, [], blocked_by)

        # Filter 4: Anomalie
        anomaly_ok, anomaly_blocked = DataAnomalyFilter.check_candle_range(
            last_candle["high"], last_candle["low"], indicators.get("atr", 0)
        )
        if not anomaly_ok:
            blocked_by.extend(anomaly_blocked)
            logger.info(f"Sygnał NONE (anomalia): {blocked_by}")
            return self._format_signal("NONE", None, 0, [], blocked_by)

        # Sprawdzenie setupów
        signal_result = self._check_setups(last_timestamp, indicators, candles)

        return signal_result

    def _check_setups(self, timestamp: datetime, indicators: Dict, candles: List[Dict]) -> Dict:
        """Sprawdza oba kierunki setupów i zwraca najwyżej oceniony wynik."""
        er30 = indicators.get("efficiency_ratio", 0)

        # Sprawdzenie reżimu
        if REGIME_UNCERTAIN_ZONE[0] < er30 < REGIME_UNCERTAIN_ZONE[1]:
            logger.info(f"Sygnał NONE (regime_unclear, ER={er30:.2f})")
            return self._format_signal("NONE", None, 0, [], ["regime_unclear"])

        candidates = []

        # Setup 1: TREND_PULLBACK
        if er30 >= TREND_PULLBACK_ER_MIN:
            for check_setup in (
                TrendPullbackSetup.check_setup,
                TrendPullbackSetup.check_setup_short,
            ):
                signal, score, reasons, blocked = check_setup(
                    indicators, candles
                )
                if signal and score >= MIN_SCORE:
                    candidates.append(
                        (
                            "TREND_PULLBACK",
                            signal,
                            score,
                            reasons,
                            blocked,
                        )
                    )

        # Setup 2: RANGE_REVERSION
        if er30 <= RANGE_REVERSION_ER_MAX:
            for check_setup in (
                RangeReversionSetup.check_setup,
                RangeReversionSetup.check_setup_short,
            ):
                signal, score, reasons, blocked = check_setup(
                    indicators, candles
                )
                if signal and score >= MIN_SCORE:
                    candidates.append(
                        (
                            "RANGE_REVERSION",
                            signal,
                            score,
                            reasons,
                            blocked,
                        )
                    )

        directions = {candidate[1] for candidate in candidates}
        if len(directions) > 1:
            logger.warning("Sprzeczne setupy EUR/USD wskazują różne kierunki.")
            return self._format_signal(
                "NONE",
                None,
                0,
                [],
                ["conflicting_setup_directions"],
            )
        if candidates:
            setup, signal, score, reasons, blocked = max(
                candidates, key=lambda candidate: candidate[2]
            )
            logger.info(f"✓ Setup {setup}: {signal} (score={score})")
            return self._format_signal(
                signal,
                candles[-1]["close"],
                score,
                reasons,
                blocked,
                setup=setup,
                indicators=indicators,
            )

        # Brak sygnału
        logger.debug("Brak sygnału (setup warunki nie spełnione)")
        return self._format_signal("NONE", None, 0, [], ["setup_conditions_not_met"])

    def _update_indicators(self, candles: List[Dict]) -> None:
        """Backend - Aktualizuje wskaźniki nowymi świecami."""
        # Dodaj ostatnią świecę do wskaźników (jeśli warm_up już się uruchomił)
        if not candles:
            return

        last_candle = candles[-1]
        close = last_candle["close"]
        high = last_candle["high"]
        low = last_candle["low"]
        volume = last_candle.get("volume")

        # Wskaźniki 1M
        self.ema9.add(close)
        self.ema21.add(close)
        self.ema55.add(close)
        self.rsi5.add(close)
        self.atr14.add(high, low, close)
        self.bb20.add(close)
        self.er30.add(close)
        if volume is not None and volume > 0:
            self.volume_sma.add(volume)
        self.atr_median.add(self.atr14.value() if self.atr14.value() else 0)

        # VWAP
        self.vwap.add(last_candle.get("datetime_utc"), high, low, close, volume)

        # Agregacja 5M i EMA20_5m
        completed_5m = self.aggregator_5m.add_candle(last_candle)
        if completed_5m:
            ema_5m = self.ema20_5m.add(completed_5m["close"])
            if ema_5m:
                self.ema20_5m_history.append(ema_5m)

        # Historia
        if self.ema9.value():
            self.ema9_history.append(self.ema9.value())
        if self.ema21.value():
            self.ema21_history.append(self.ema21.value())
        if self.ema55.value():
            self.ema55_history.append(self.ema55.value())
        if self.rsi5.value():
            self.rsi5_history.append(self.rsi5.value())
        self.close_history.append(close)

    def _collect_indicators(self, last_candle: Dict) -> Dict:
        """Backend - Zbiera wszystkie wartości wskaźników."""
        atr_value = self.atr14.value()
        atr_pips = (atr_value / PIP) if atr_value else 0
        atr_median = self.atr_median.value()
        # Obie wartości muszą być w tych samych jednostkach (cena), inaczej iloraz jest ~10 000 razy za duży
        atr_ratio = (atr_value / atr_median) if atr_value and atr_median and atr_median > 0 else 0

        ema55_slope = None
        if len(self.ema55_history) >= 10:
            slope_change = self.ema55_history[-1] - self.ema55_history[-10]
            ema55_slope = slope_change / 10

        current_volume = last_candle.get("volume")
        average_volume = self.volume_sma.value()
        relative_volume = (
            current_volume / average_volume
            if current_volume is not None
            and current_volume > 0
            and average_volume is not None
            and average_volume > 0
            else None
        )

        return {
            "atr": atr_value,
            "atr_pips": atr_pips,
            "atr_ratio": atr_ratio,
            "ema9": self.ema9.value(),
            "ema21": self.ema21.value(),
            "ema55": self.ema55.value(),
            "ema55_slope": ema55_slope,
            "rsi5": self.rsi5.value(),
            "rsi5_history": self.rsi5_history[-10:] if len(self.rsi5_history) > 0 else [],
            "bb_zscore": self.bb20.value().get("zscore", 0) if self.bb20.value() else 0,
            "bollinger_bands": self.bb20.value() if self.bb20.value() else {},
            "efficiency_ratio": self.er30.value() or 0,
            "vwap": self.vwap.value(),
            "relative_volume": relative_volume,
            "ema20_5m": self.ema20_5m.value(),
            "ema20_5m_slope": self._calculate_ema20_5m_slope(),
            "is_prime_session": self._is_prime_session(datetime.now(UTC_TIMEZONE)),
        }

    def _calculate_ema20_5m_slope(self) -> float:
        """Backend - Oblicza nachylenie EMA20 na świecach 5M (ostatnie 10 świec)."""
        if len(self.ema20_5m_history) < 10:
            return 0.0
        # Nachylenie = zmiana w ostatnich 10 świecach 5M
        slope = self.ema20_5m_history[-1] - self.ema20_5m_history[-10]
        return slope / 10

    @staticmethod
    def _is_prime_session(utc_time: datetime) -> bool:
        """Backend - Sprawdza czy to prime time (12:00-16:00 UTC)."""
        time_only = utc_time.time()
        return PRIME_SESSION_START_UTC <= time_only < PRIME_SESSION_END_UTC

    def _format_signal(
        self,
        signal: str,
        price: Optional[float],
        score: int,
        reasons: List[str],
        blocked_by: List[str],
        setup: Optional[str] = None,
        indicators: Optional[Dict] = None,
    ) -> Dict:
        """Backend - Formatuje wynik na JSON."""
        result = {
            "instrument": INSTRUMENT,
            "signal": signal,
            "price": float(price) if price else None,
            "timestamp": datetime.now(UTC_TIMEZONE).isoformat(),
            "setup": setup,
            "score": score,
            "reasons": reasons,
            "blocked_by": blocked_by if blocked_by else None,
            "params": indicators or {},
            "max_hold_minutes": MAX_HOLD_MINUTES,
        }

        # Dodaj TP/SL jeśli to sygnał
        if signal in ("LONG", "SHORT") and indicators:
            atr = indicators.get("atr", 0)
            if atr > 0:
                sl_pips, tp_pips = calculate_risk_reward(atr, PIP)
                result["tp_pips"] = tp_pips
                result["sl_pips"] = sl_pips
                
                current_price = float(price) if price else 0
                if signal == "LONG":
                    result["tp_price"] = current_price + tp_pips * PIP
                    result["sl_price"] = current_price - sl_pips * PIP
                else:  # SHORT
                    result["tp_price"] = current_price - tp_pips * PIP
                    result["sl_price"] = current_price + sl_pips * PIP

        # Aktualizuj cooldown jeśli to LONG/SHORT
        if signal in ("LONG", "SHORT"):
            self.last_signal_time = datetime.now(UTC_TIMEZONE)
            self.last_signal_direction = signal
            logger.info(f"Cooldown started: {signal} at {self.last_signal_time.isoformat()}")

        return result


def main():
    """Frontend - Główna funkcja (entry point)."""
    parser = argparse.ArgumentParser(
        description="Algorytm mikrotransakcji dla EURUSD"
    )
    parser.add_argument("--loop", action="store_true", help="Czeka na nową świecę")
    args = parser.parse_args()

    try:
        strategy = EURUSDStrategyV1()

        # Pobierz świece z bazy
        logger.info(f"Pobieranie świec dla {INSTRUMENT}...")
        candles = strategy.db.fetch_candles(INSTRUMENT, limit=500)

        if len(candles) < MIN_CANDLE_HISTORY:
            logger.error(f"Za mało świec w bazie ({len(candles)})")
            sys.exit(1)

        # Warm-up wskaźników
        strategy.warm_up(candles)

        # Generuj sygnał
        signal_result = strategy.generate_signal(candles)

        # Drukuj JSON (frontend)
        print(json.dumps(signal_result, indent=2))

        # Zapisz do bazy
        if signal_result["signal"] in ("LONG", "SHORT"):
            try:
                was_saved = strategy.db.save_signal(signal_result, len(candles))
                if was_saved:
                    logger.info("Sygnał zapisany do bazy. Emituję potwierdzenie dźwiękowe...")
                    play_signal_confirmation()
            except Exception as e:
                logger.error(f"Błąd przy zapisie sygnału: {e}")
                play_error_alert()

    except KeyboardInterrupt:
        logger.info("Przerwano przez użytkownika")
        sys.exit(0)
    except Exception as e:
        logger.error(f"Krytyczny błąd: {e}", exc_info=True)
        play_error_alert()
        sys.exit(1)


if __name__ == "__main__":
    main()
