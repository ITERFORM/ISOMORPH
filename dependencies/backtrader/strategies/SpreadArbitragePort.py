"""
SpreadArbitragePort — port of C++ SpreadArbitrageDetector (tests/new/src/detectors/spread_arbitrage_detector.cpp)

C++ original: finds best bid and best ask across exchanges; crossed spread =
arbitrage opportunity.

Single-symbol OHLCV port: close vs rolling mean (fair value). When close trades
below fair value by spread_bps, it's a dislocation — LONG for reversion to fair
value. Exit when close converges back.

Long-only — BTQuant close_order() always sells, cannot cover shorts.

BTQuant contract:
  * buy_or_short_condition()  -> self.create_order(action='BUY')
  * sell_or_cover_condition() -> self.close_order(self.active_orders[-1])
  * percent_sizer > 0
  * No next() override
"""

from backtrader.strategies.base import BaseStrategy


class SpreadArbitragePort(BaseStrategy):
    """Long price dislocation: close below fair value by spread_bps, revert to mean."""

    params = (
        ('percent_sizer', 0.10),
        ('backtest', None),
        ('lookback_window', 60),
        ('spread_bps', 10.0),
        ('debug', False),
    )

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.dataclose = self.datas[0].close
        self._price_history = []

    def _tick(self):
        self._price_history.append(float(self.dataclose[0]))

    def _fair_value(self):
        if len(self._price_history) < self.p.lookback_window:
            return None
        window = self._price_history[-self.p.lookback_window:]
        return sum(window) / len(window)

    def buy_or_short_condition(self):
        self._tick()
        fair = self._fair_value()
        if fair is None or fair == 0.0:
            return False

        # Close below fair value by spread_bps -> dislocation -> LONG
        deviation_bps = ((fair - self.dataclose[0]) / fair) * 10000.0
        if deviation_bps >= self.p.spread_bps:
            self.create_order(action='BUY')
            return True

        return False

    def sell_or_cover_condition(self):
        self._tick()
        fair = self._fair_value()
        if fair is None:
            return False

        # Exit when price converges back to fair value
        if self.position.size > 0 and self.dataclose[0] >= fair:
            self.close_order(self.active_orders[-1])
            return True

        return False
