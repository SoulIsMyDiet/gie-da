"""Backend: ustawienia strategii mikrotransakcji BTC/USD."""

from datetime import date, time, timedelta
import os
from pathlib import Path
from zoneinfo import ZoneInfo

DB_SYMBOL = "BTC/USD"
INSTRUMENT_NAME = "BTCUSD"
INSTRUMENT_PARAMS_NAME = "BTC/USD"
STRATEGY_NAME = "Claude-sonnet55/BTCUSDStrategyV1"
STRATEGY_CONTEXT = (
    "Strategia Claude-sonnet55/BTCUSDStrategyV1 ocenia zamknięte świece "
    "BTC/USD M1 z kwotowaniami BID/ASK, używa kompletnych świec M5 "
    "i blokuje wynik przy braku "
    "wymaganej rozgrzewki lub po luce resetującej segment."
)
WARSAW = ZoneInfo("Europe/Warsaw")
UTC = ZoneInfo("UTC")
NEW_YORK = ZoneInfo("America/New_York")

PRICE_DECIMALS = 2
VOLUME_RELIABLE = False
CANDLE_DURATION = timedelta(minutes=1)
SECONDS_PER_MINUTE = 60
SECONDS_PER_HOUR = 60 * SECONDS_PER_MINUTE
MAX_UTC_OFFSET_MINUTES = 14 * 60
GAP_LOOKBACK_MINUTES = 60
ATR_MEDIAN_PERIOD = 200
MACD_FAST = 12
MACD_SLOW = 26
MACD_SIGNAL = 9
MAX_SCORE = 100
BASIS_POINTS_PER_UNIT = 10000
PERCENT_PER_UNIT = 100
ASSUMED_SLIPPAGE_BPS = 0.0
CANDLE_QUERY_LIMIT_PADDING = 120
MAX_HOLD_MINUTES = 20
MAX_STALE_MINUTES = 3
COOLDOWN_MINUTES = 5
SAVE_NONE_SIGNALS = False
BEEP_ENABLED = True
BEEP_FREQUENCY_HZ = 1000
BEEP_DURATION_MS = 120
BEEP_PAUSE_MS = 100
POLL_INTERVAL_SECONDS = 1
WAIT_FOR_CANDLE_SECONDS = 20
HISTORY_LIMIT = 5000
STATE_FILE = Path(
    os.environ.get(
        "BTCUSD_CLAUDE_STATE_FILE",
        str(Path.home() / ".gie_da" / "claude_btcusd_state.json"),
    )
)

M1_WARMUP_CANDLES = 100
M5_WARMUP_CANDLES = 100
FIVE_MINUTE_PERIOD = 5
MINIMUM_M1_CANDLES_PER_M5 = 4
FIVE_MINUTE_EMA = 20
SQUEEZE_BREAKOUT_WARMUP_CANDLES = 240
UTC_SESSION_RANGES = (
    ("ASIA", time(0), time(7)),
    ("EUROPE", time(7), time(13)),
    ("OVERLAP", time(13), time(17)),
    ("US", time(17), time(21)),
    ("LATE", time(21), None),
)
EMA_FAST = 9
EMA_MID = 21
EMA_SLOW = 55
RSI_PERIOD = 5
ATR_PERIOD = 14
ER_PERIOD = 30
BB_PERIOD = 20
BB_DEVIATIONS = 2.0
BB_PERCENTILE_LOOKBACK = 100
DONCHIAN_PERIOD = 20
VOLUME_PERIOD = 20
RANGE_MEDIAN_PERIOD = 20

SQUEEZE_MAX_PERCENTILE = 20.0
SQUEEZE_MIN_BODY_RATIO = 0.45
SQUEEZE_MAX_RANGE_ATR = 3.0
PULLBACK_LOOKBACK = 5
PULLBACK_DISTANCE_ATR = 0.25
PULLBACK_MIN_ER = 0.25
PULLBACK_RSI_MIDPOINT = 50.0
SWEEP_RSI_LONG_MAX = 30.0
SWEEP_RSI_SHORT_MIN = 70.0
SWEEP_MIN_WICK_RATIO = 0.35

CORE_SCORE = 60
BONUS_SCORE = 10
MIN_SCORE = 70
WEEKEND_MIN_SCORE = 80
THIN_SESSION_MIN_SCORE = 80
# Wartość False blokuje weekend oraz sesje ASIA i LATE.
OFFHOURS_ENABLED = True
BONUS_RELATIVE_VOLUME = 1.2
BONUS_BODY_RATIO = 0.65
BONUS_EFFICIENCY_RATIO = 0.5
TP_ATR = 2.0
SL_ATR = 1.25
MIN_NET_REWARD_RISK = 1.2
MIN_TARGET_BPS = 8.0

# Terminy należy uzupełniać świadomym kalendarzem; strategia nie odpytuje API.
US_DATA_RELEASE_DATES = ()
FOMC_DATES = ()
NEWS_BLACKOUT_MINUTES = 5
US_CASH_OPEN = time(9, 30)
US_DATA_RELEASE_TIMES = (time(8, 30), time(9, 30), time(10, 0))
FOMC_ANNOUNCEMENT_TIME = time(14, 0)
US_CASH_OPEN_BLACKOUT_MINUTES = 2
# Uwzględnia scenariusz blokady do 14:10 ET po komunikacie o 14:00 ET.
FOMC_BLACKOUT_AFTER_MINUTES = 10
# NEWS_BLACKOUTS zawiera pary: data i godzina wydarzenia w strefie Nowego Jorku.
NEWS_BLACKOUTS: tuple[tuple[date, time], ...] = ()
# HIGH_IMPACT_DAYS zawiera dni kalendarzowe strefy Nowego Jorku blokowane w całości.
HIGH_IMPACT_DAYS: tuple[date, ...] = ()
# Dzień tygodnia używa numeracji datetime: poniedziałek=0, piątek=4.
OPTIONS_EXPIRY_WEEKDAY = 4
OPTIONS_EXPIRY_TIME_UTC = time(8, 0)
# Blokuje pierwszą minutę każdej godziny UTC.
HOUR_START_BLACKOUT_MINUTES = 1

SIGNAL_PARAMS_EXTRA_KEYS = (
    "setup",
    "score",
    "tp_price",
    "sl_price",
    "spread_bps",
    "net_reward_risk",
    "atr14_bps",
    "rsi5",
    "efficiency_ratio_30",
    "rel_volume",
    "session_name",
)
SIGNAL_PARAMS_MAX_BYTES = 512
CALIBRATION_THRESHOLDS = (60, 70, 80, 90)
CALIBRATION_MINIMUM_TEST_TRADES = 5
CALIBRATION_TRAIN_FRACTION = 0.7
