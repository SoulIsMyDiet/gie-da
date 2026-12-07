"""Strategie wzorcowe tworzone bez udziału modeli AI."""

from .models import Candle
from .random.config import STRATEGY_NAME as RANDOM_STRATEGY_NAME
from .random.randomStrategyV1 import RandomStrategyV1
from .simple.config import STRATEGY_NAME as SIMPLE_V1_STRATEGY_NAME
from .simple.configV2 import REQUIRED_CANDLE_COUNT as SIMPLE_V2_CANDLE_COUNT
from .simple.configV2 import STRATEGY_NAME as SIMPLE_V2_STRATEGY_NAME
from .simple.simpleStrategyV1 import SimpleStrategyV1
from .simple.simpleStrategyV2 import SimpleStrategyV2

__all__ = [
    "RANDOM_STRATEGY_NAME",
    "SIMPLE_V1_STRATEGY_NAME",
    "SIMPLE_V2_CANDLE_COUNT",
    "SIMPLE_V2_STRATEGY_NAME",
    "Candle",
    "RandomStrategyV1",
    "SimpleStrategyV1",
    "SimpleStrategyV2",
]
