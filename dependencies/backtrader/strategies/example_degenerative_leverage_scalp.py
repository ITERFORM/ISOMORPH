"""DegenerativeLeverageScalp -- example run (repo idiom).

Same call shape as every other strategy in this repo:

    from backtrader.utils.backtest import backtest
    backtest(DegenerativeLeverageScalp, coin='BTC', ...)

Two things this example makes explicit (see the docstring pitfalls):
- The leverage tier needs the fork's LeverageBroker. The DEFAULT
  broker of backtest() is not margin-enforcing, so the x100-2500
  tier runs degenerately there (no liquidation, cash not scaled
  by margin). For the HONEST measurement use
  backtest_with_leverage() or the harness in .daedalus/research/
  degen_scalp.py (own Cerebro + LeverageBroker, isolated mode).
- The strategy is BaseStrategy, not bt.Strategy: it has no
  __init__/next, so the params_mode="mtf" wrapper of backtest()
  cannot wrap it. Pass params= as a plain dict.

Data comes from the DB (coin/collateral/interval/date range) --
the loader is the repo's PolarsDataLoader; it needs the MSSQL
creds (see btq_secrets). The 1h panel parquet at .daedalus/research/
is an offline alternative: pass data= with the filtered frame.

Aufruf (repo root):
    cd /home/alca/projects/PubBTQuant
    python3 dependencies/backtrader/strategies/example_degenerative_leverage_scalp.py [--offline]

Offline mode (--offline) reads the panel parquet and passes data=
directly -- no DB needed.
"""
import os
import sys

ROOT = "/home/alca/projects/PubBTQuant"
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "dependencies"))

from backtrader.utils.backtest import backtest
from backtrader.strategies.DegenerativeLeverageScalp import DegenerativeLeverageScalp

PARAMS = {
    "vwap_window": 168, "z_thr": 1.5, "horizon_bars": 6,
    "adv_window": 96, "impact_k": 0.003, "impact_alpha": 0.5,
    "maintenance_margin": 0.05,
    "leverage_min": 100.0, "leverage_max": 2500.0, "eta": 0.90,
    "commission_rate": 0.00075, "spread_rate": 0.0,
    "iae_buffer": 0.10, "reentry_bars": 12,
}


def main():
    offline = "--offline" in sys.argv
    if offline:
        import polars as pl
        panel = os.path.join(ROOT, ".daedalus", "research", "panel_long.parquet")
        p = pl.read_parquet(panel)
        df = (p.filter(pl.col("coin") == "BTC")
              .sort("TimestampStart").drop("coin"))
        final = backtest(
            DegenerativeLeverageScalp,
            data=df,
            coin="BTC",
            collateral="USDT",
            interval="1h",
            init_cash=100000,
            params=PARAMS,
            quantstats=False,
            plot=False,
        )
    else:
        final = backtest(
            DegenerativeLeverageScalp,
            coin="BTC",
            collateral="USDT",
            start_date="2024-01-01",
            end_date="2024-02-15",
            interval="1h",
            init_cash=100000,
            params=PARAMS,
            quantstats=False,
            plot=False,
        )

    # The honest readout: the strategy's telemetry survives the run
    # on the class (seen dict). The equity number above is NOT a
    # meaningful return -- the default broker cannot represent the
    # leverage tier (no liquidation, cash not margin-scaled), which
    # is exactly why it prints nan/degenerate. For the margin-enforcing
    # path see backtest_with_leverage() / degen_scalp.py harness.
    seen = getattr(DegenerativeLeverageScalp, "seen", None) or {}
    ne = seen.get("n_entries") or 0
    print(f"telemetry: entries={ne} liq={seen.get('n_liq', 0)} "
          f"meanL={round(seen.get('sum_leverage', 0) / max(ne, 1), 1) if ne else 0}x "
          f"final={final:,.2f}")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(f"An error occurred: {e}")
        import traceback
        traceback.print_exc()
