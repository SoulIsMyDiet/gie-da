"""Proste algorytmy wzorcowe oparte na trendzie świec."""

from .config import STRATEGY_NAME as V1_STRATEGY_NAME
from .configV2 import REQUIRED_CANDLE_COUNT as V2_REQUIRED_CANDLE_COUNT
from .configV2 import STRATEGY_NAME as V2_STRATEGY_NAME
from .simpleStrategyV1 import SimpleStrategyV1
from .simpleStrategyV2 import SimpleStrategyV2

__all__ = [
    "V1_STRATEGY_NAME",
    "V2_REQUIRED_CANDLE_COUNT",
    "V2_STRATEGY_NAME",
    "SimpleStrategyV1",
    "SimpleStrategyV2",
]
