"""DegenerativeLeverageScalp -- example run.

What this example shows:
- The strategy on the fork's OWN LeverageBroker (margin-enforcing,
  liquidation-checking, isolated mode) -- NOT the stock broker.
  The leverage tier (x100-2500) is only representable there.
- The broker is built BEFORE the first set_leverage (set_leverage
  clamps to p.max_leverage AT CALL TIME -- a pitfall of Leverage.py).
- Commission+slippage on the broker; the strategy's cost gate uses
  the SAME rates (commission_rate param) -- broker and strategy must
  agree or the cost gate measures the wrong thing.
- Telemetry: the strategy's `seen` dict (entries, liquidations,
  block counters, leverage sums) is the honest readout -- the
  equity curve of this tier is a lottery (see the docstring).

Aufruf (repo root):
    cd /home/alca/projects/PubBTQuant
    python3 dependencies/backtrader/strategies/example_degenerative_leverage_scalp.py [--coins N] [--cash 100000]

Data: the 1h panel at .daedalus/research/panel_long.parquet (coin,
ts, o, h, l, c, v). Wer runs this example without that panel must
swap the loader for their own feed (CustomData over a polars frame).

Expected output (first 3 coins, 100k wallet, measured 2026-10-06):

    AAVE: entries=1 liq=1 total= -98.0%
    ADA:  entries=1 liq=1 total= +200.7%
    AVAX: entries=1 liq=1 total= -95.2%

The result IS the degeneracy: the first entry at 230-370x on a
100k wallet liquidates inside its own entry window. This example
starts the tier and reports it honestly; it does not pretend the
tier is profitable.
"""
import os
import sys

ROOT = "/home/alca/projects/PubBTQuant"
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "dependencies"))

import backtrader as bt
from backtrader.strategies.DegenerativeLeverageScalp import DegenerativeLeverageScalp
from backtrader.Leverage import LeverageBroker
from backtrader.strategies.base import CustomData

PANEL = os.path.join(ROOT, ".daedalus", "research", "panel_long.parquet")

DEFAULT_PARAMS = {
    "vwap_window": 168, "z_thr": 1.5, "horizon_bars": 6,
    "adv_window": 96, "impact_k": 0.003, "impact_alpha": 0.5,
    "maintenance_margin": 0.05,
    "leverage_min": 100.0, "leverage_max": 2500.0, "eta": 0.90,
    "commission_rate": 0.00075, "spread_rate": 0.0,
    "iae_buffer": 0.10, "reentry_bars": 12,
    "backtest": True,
}


def run_coin(df, init_cash=100000.0):
    DegenerativeLeverageScalp.seen = None
    cerebro = bt.Cerebro(oldbuysell=True, runonce=True, stdstats=False)
    cerebro.adddata(CustomData(dataname=df))

    # THE LEVERAGE BROKER, NOT THE STOCK BROKER.
    # max_leverage BEFORE the first set_leverage (the clamp is at call time).
    broker = LeverageBroker()
    broker.p.max_leverage = DEFAULT_PARAMS["leverage_max"]
    broker.p.maintenance_margin_ratio = DEFAULT_PARAMS["maintenance_margin"]
    broker.p.margin_mode = "isolated"
    broker.set_leverage(DEFAULT_PARAMS["leverage_min"])
    broker.setcash(init_cash)
    broker._cash = init_cash          # LeverageBroker keeps its own cash
    broker.startingcash = init_cash
    cerebro.broker = broker

    cerebro.addstrategy(DegenerativeLeverageScalp, **DEFAULT_PARAMS)
    res = cerebro.run()
    strat_obj = res[0]
    seen = dict(getattr(DegenerativeLeverageScalp, "seen", None) or {})
    return seen, cerebro.broker.getvalue()


def main():
    import polars as pl
    n_coins = None
    cash = 100000.0
    if "--coins" in sys.argv:
        n_coins = int(sys.argv[sys.argv.index("--coins") + 1])
    if "--cash" in sys.argv:
        cash = float(sys.argv[sys.argv.index("--cash") + 1])

    p = pl.read_parquet(PANEL)
    if n_coins:
        p = p.filter(pl.col("coin").is_in(
            p["coin"].unique().sort().head(n_coins).to_list()))
    coins = sorted(p["coin"].unique().to_list())

    print(f"panel={PANEL} coins={len(coins)} cash={cash:,.0f}")
    for coin in coins:
        df = p.filter(pl.col("coin") == coin)
        try:
            seen, final = run_coin(df, cash)
        except Exception as e:
            print(f"  {coin}: ERROR {type(e).__name__}: {e}")
            continue
        ne = seen.get("n_entries") or 0
        meanL = round(seen.get("sum_leverage", 0) / max(ne, 1), 1) if ne else None
        print(f"  {coin}: entries={ne} liq={seen.get('n_liq', 0)} "
              f"meanL={meanL}x final={final:,.2f} "
              f"total={100*(final/cash-1.0):+.1f}%")
        print(f"    blocks: iae={seen.get('n_iae_block',0)} "
              f"edge={seen.get('n_edge_block',0)} tf={seen.get('n_tf_block',0)} "
              f"band={seen.get('n_band_block',0)} capped={seen.get('n_capped',0)}")


if __name__ == "__main__":
    main()
