"""
StopHuntPort — port of C++ StopHuntDetector (tests/new/src/detectors/stop_hunt_detector.cpp)

C++ original: compares each exchange's price to the cross-exchange median; when one
exchange deviates beyond threshold_pct it flags a stop hunt and fades it.

Single-symbol OHLCV port: rolling median of close = fair value. When close deviates
beyond stop_hunt_pct below the median (hunt down), we LONG the reversion. Long-only
because BTQuant close_order() always sells — cannot cover shorts.

BTQuant contract:
  * buy_or_short_condition()  -> self.create_order(action='BUY')
  * sell_or_cover_condition() -> self.close_order(self.active_orders[-1])
        NEVER create_order(action='SELL') — it stalls the strategy.
  * percent_sizer > 0 or size is 0 -> no trades.
  * All constants from self.p.<name>, never hardcoded.
  * No next() override — the base owns it.
  * History maintained in both condition methods (PolarsData len() is 0 during run).
"""

from backtrader.strategies.base import BaseStrategy


class StopHuntPort(BaseStrategy):
    """Fade stop-hunt spikes: deviation below rolling median = fake move, long the reversion."""

    params = (
        ('percent_sizer', 0.10),
        ('backtest', None),
        ('median_window', 50),
        ('stop_hunt_pct', 0.5),
        ('debug', False),
    )

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.dataclose = self.datas[0].close
        self._price_history = []

    def _tick(self):
        """Append current close to history (called from both condition methods)."""
        self._price_history.append(float(self.dataclose[0]))

    def _median(self):
        if len(self._price_history) < self.p.median_window:
            return None
        window = self._price_history[-self.p.median_window:]
        sorted_w = sorted(window)
        n = len(sorted_w)
        if n % 2 == 0:
            return (sorted_w[n // 2 - 1] + sorted_w[n // 2]) / 2.0
        return sorted_w[n // 2]

    def buy_or_short_condition(self):
        self._tick()
        median = self._median()
        if median is None or median == 0.0:
            return False

        deviation_pct = ((self.dataclose[0] - median) / median) * 100.0

        # Price spiked BELOW median -> hunt down -> LONG the reversion
        if deviation_pct < -self.p.stop_hunt_pct:
            self.create_order(action='BUY')
            return True

        return False

    def sell_or_cover_condition(self):
        self._tick()
        median = self._median()
        if median is None:
            return False

        # Long: exit when price crosses back above median (hunt unwound)
        if self.position.size > 0 and self.dataclose[0] >= median:
            self.close_order(self.active_orders[-1])
            return True

        return False
