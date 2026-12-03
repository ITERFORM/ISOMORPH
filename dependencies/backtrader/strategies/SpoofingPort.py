"""
SpoofingPort — port of C++ SpoofingDetector (tests/new/src/detectors/spoofing_detector.cpp)

C++ original: detects spoofing — large orders placed and quickly cancelled.
A spoofed level is a fake signal; trade the opposite direction.

Single-symbol OHLCV port: wick rejection as proxy for spoofing.
Long lower wick = price pushed down then rejected = spoofing below = support = LONG.

Long-only — BTQuant close_order() always sells, cannot cover shorts.

BTQuant contract:
  * buy_or_short_condition()  -> self.create_order(action='BUY')
  * sell_or_cover_condition() -> self.close_order(self.active_orders[-1])
  * percent_sizer > 0
  * No next() override
"""

from backtrader.strategies.base import BaseStrategy


class SpoofingPort(BaseStrategy):
    """Long on rejection: long lower wick = spoofing below price = support."""

    params = (
        ('percent_sizer', 0.10),
        ('backtest', None),
        ('wick_threshold_pct', 0.5),
        ('lookback_window', 30),
        ('debug', False),
    )

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.dataopen = self.datas[0].open
        self.datahigh = self.datas[0].high
        self.datalow = self.datas[0].low
        self.dataclose = self.datas[0].close

    def buy_or_short_condition(self):
        high = self.datahigh[0]
        low = self.datalow[0]
        open_ = self.dataopen[0]
        close = self.dataclose[0]

        body = abs(close - open_)
        if body <= 0:
            return False

        lower_wick = min(close, open_) - low
        total_range = high - low
        if total_range <= 0:
            return False

        # Lower wick is a significant fraction of range = rejection of lower prices
        lower_wick_pct = (lower_wick / total_range) * 100.0
        if lower_wick_pct >= self.p.wick_threshold_pct:
            # Close in upper half of range = rejection held
            if close >= (low + total_range * 0.5):
                self.create_order(action='BUY')
                return True

        return False

    def sell_or_cover_condition(self):
        if self.position.size <= 0 or len(self.active_orders) == 0:
            return False

        entry_price = self.active_orders[-1].entry_price
        high = self.datahigh[0]
        low = self.datalow[0]
        open_ = self.dataopen[0]
        close = self.dataclose[0]

        lower_wick = min(close, open_) - low
        risk = lower_wick if lower_wick > 0 else (high - low) * 0.5

        if risk > 0 and close >= entry_price + risk:
            self.close_order(self.active_orders[-1])
            return True

        return False
