"""
LiquidityImbalancePort — port of C++ LiquidityImbalanceDetector (tests/new/src/detectors/liquidity_imbalance_detector.cpp)

C++ original: compares orderbook depth across exchanges; thinnest exchange is
vulnerable. Direction from bid/ask imbalance: heavy asks = potential pump (LONG).

Single-symbol OHLCV port: wick imbalance as proxy for orderbook pressure.
Long lower wick = buying pressure below price (support) = LONG.
Ratio lower_wick/upper_wick measures imbalance depth.

Long-only — BTQuant close_order() always sells, cannot cover shorts.

BTQuant contract:
  * buy_or_short_condition()  -> self.create_order(action='BUY')
  * sell_or_cover_condition() -> self.close_order(self.active_orders[-1])
  * percent_sizer > 0
  * No next() override
"""

from backtrader.strategies.base import BaseStrategy


class LiquidityImbalancePort(BaseStrategy):
    """Long on buying pressure: long lower wick = demand below price."""

    params = (
        ('percent_sizer', 0.10),
        ('backtest', None),
        ('depth_ratio_threshold', 3.0),
        ('imbalance_threshold', 0.3),
        ('debug', False),
    )

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.dataopen = self.datas[0].open
        self.datahigh = self.datas[0].high
        self.datalow = self.datas[0].low
        self.dataclose = self.datas[0].close

    def _wicks(self):
        high = self.datahigh[0]
        low = self.datalow[0]
        open_ = self.dataopen[0]
        close = self.dataclose[0]
        upper_wick = high - max(close, open_)
        lower_wick = min(close, open_) - low
        body = abs(close - open_)
        return upper_wick, lower_wick, body

    def buy_or_short_condition(self):
        upper_wick, lower_wick, body = self._wicks()

        if body <= 0 or upper_wick <= 0:
            return False

        # Lower wick dominates = buying pressure below = LONG
        if lower_wick / upper_wick > self.p.depth_ratio_threshold:
            imbalance = lower_wick / (lower_wick + upper_wick)
            if imbalance > self.p.imbalance_threshold:
                self.create_order(action='BUY')
                return True

        return False

    def sell_or_cover_condition(self):
        if self.position.size <= 0:
            return False

        upper_wick, lower_wick, body = self._wicks()
        if body <= 0 or lower_wick <= 0:
            return False

        # Exit when imbalance reverses: upper wick now dominates
        if upper_wick / lower_wick > self.p.depth_ratio_threshold:
            self.close_order(self.active_orders[-1])
            return True

        return False
