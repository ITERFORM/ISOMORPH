"""
WhaleFrontRunPort — port of C++ WhaleFrontRunDetector (tests/new/src/detectors/whale_frontrun_detector.cpp)

C++ original: detects whale trades (size >= threshold_usd) and checks if other
exchanges have reacted (lagging). If enough lag, front-run opportunity.

Single-symbol OHLCV port: volume spike as proxy for whale trade. When volume
exceeds avg_volume * threshold, a whale move is in progress — LONG for momentum
continuation. Exit after max_hold_bars.

Long-only — BTQuant close_order() always sells, cannot cover shorts.

BTQuant contract:
  * buy_or_short_condition()  -> self.create_order(action='BUY')
  * sell_or_cover_condition() -> self.close_order(self.active_orders[-1])
  * percent_sizer > 0
  * No next() override
"""

from backtrader.strategies.base import BaseStrategy


class WhaleFrontRunPort(BaseStrategy):
    """Long on whale-sized volume spikes: momentum continuation."""

    params = (
        ('percent_sizer', 0.10),
        ('backtest', None),
        ('volume_threshold_mult', 3.0),
        ('lookback_window', 60),
        ('max_hold_bars', 20),
        ('debug', False),
    )

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.datavolume = self.datas[0].volume
        self.dataclose = self.datas[0].close
        self._volume_history = []
        self._entry_bar_count = None

    def _tick(self):
        self._volume_history.append(float(self.datavolume[0]))

    def _avg_volume(self):
        if len(self._volume_history) < self.p.lookback_window:
            return None
        window = self._volume_history[-self.p.lookback_window:]
        return sum(window) / len(window)

    def buy_or_short_condition(self):
        self._tick()
        avg_vol = self._avg_volume()
        if avg_vol is None or avg_vol <= 0:
            return False

        # Whale-sized volume spike = momentum continuation
        if self.datavolume[0] > avg_vol * self.p.volume_threshold_mult:
            self.create_order(action='BUY')
            self._entry_bar_count = len(self._volume_history)
            return True

        return False

    def sell_or_cover_condition(self):
        self._tick()
        if self.position.size <= 0 or self._entry_bar_count is None:
            return False

        # Exit after max_hold_bars
        if len(self._volume_history) - self._entry_bar_count >= self.p.max_hold_bars:
            self.close_order(self.active_orders[-1])
            self._entry_bar_count = None
            return True

        return False
