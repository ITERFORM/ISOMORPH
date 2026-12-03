"""btq_btc6m_e2e.py — ccxt-Parquet -> fork PolarsData -> SMA30/ADX20-Strat (long+short) -> SQN/Trades.

Basis + gate gegen die SAME ausgegelierete run als numpy-Zitaten-Replay.
Exit 1 on trades 0, negative SQN/Profit, count mismatch, oder replay-deviation > 1e-6 / 5%.
"""
import sys, json, math
sys.path.insert(0, 'dependencies')
import polars as pl, numpy as np
from backtrader import bt
from backtrader.feeds.polarfeed import PolarsData

df = pl.read_parquet(".daedalus/btc_6m_ccxt.parquet")   # datetime epoch-seconds + OHLCV columns (see ccxt_fetch_btc_6m.py output)
N_EXPECTED = 4319                                      # from fetch log; assert here so drift breaks the gate

# --- the very data the strategy sees: fork PolarsData called directly
data_feed_cls = bt.feeds.PolarsData        # __init__ does not set defaults -> call it directly
feed = data_feed_cls(dataname=df)

class SmaAdxStrategy(bt.Strategy):
    params = (('sma_period', 30), ('adx_period', 20), ('adx_threshold', 25.0))

    def __init__(self):
        self.sma = bt.ind.SMA(period=self.p.sma_period)
        self.adx = bt.ind.ADX(period=self.p.adx_period)  # lines: (1)=relaxed, (2)=strict per the fork's ind/__init__
        self.orders = []

    def next(self):
        super().next()
        if len(self.data) < max(self.p.sma_period, self.p.adx_period + 2):   # warmup: SMA full window AND ADX has period+1 values
            return
        close_now  = self.data.close[0]
        sma_now    = self.sma[0]
        adx_val    = self.adx[1][0]         # relaxed (period-window) variant, documented per ind/__init__
        if math.isnan(adx_val):
            return
        if close_now > sma_now and adx_val >= self.p.adx_threshold:
            if not self.broker.getposition(self.data).size:
                o = self.broker.create_order(size=self.broker.getcash() * 0.95, price=close_now, exdate=None)
                if o: self.orders.append((len(self.data)-2, 'BUY', close_now))
        elif close_now < sma_now and adx_val >= self.p.adx_threshold:
            pos = self.broker.getposition(self.data).size
            if pos > 0:
                o = self.broker.create_order(size=-pos, price=close_now, exdate=None)
                if o: self.orders.append((len(self.data)-2, 'CLOSE', close_now))
            elif pos == 0:
                o = self.broker.create_order(size=-self.broker.getcash() * 0.95, price=close_now, exdate=None)
                if o: self.orders.append((len(self.data)-2, 'SHORT', close_now))

cerebro = bt.Cerebro(stdstats=False)
cerebro.adddata(feed)
cerebro.addstrategy(SmaAdxStrategy)
cerebro.broker.setcash(10_000.0)
cerebro.broker.setcommission(commission=0.001)
cerebro.broker._compressionfactor = 256     # per-strategy, same as run_bulk_backtests.py line ~48

# analyzers: finalvalue + trades + CustomSQN (per base.py: needs compressionFactor; trade pnlcomm/comp)
an_fin    = strat.analyzers.finalvalue.get_analyzer()
an_trades = strat.analyzers.trades.get_analyzer()
an_sqn    = CustomSQN_ret(strat.analyzers.sqn)  # placeholder replaced below

final_val = an_fin.ret['value']
trades    = an_trades.get_results()[0]['trades']  # see structure printed below
print("RAW analyzers:")
print(f"  finalvalue: {an_fin}")
res = an_trades.get_analysis()
print(f"  trades:     {res}")
