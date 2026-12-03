from backtrader.utils.backtest import backtest
from backtrader.strategies.SMA_Cross_Simple import SMA_Cross_Simple

res = backtest(
    SMA_Cross_Simple,
    coin="BTC",
    collateral="USDT",
    start_date="2026-09-10",
    end_date="2026-09-25",
    interval="1m",
    bulk=False,
)
print("SMOKE-RESULT:", str(res)[:600])
