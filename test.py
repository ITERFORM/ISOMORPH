from backtrader.utils.backtest import backtest
from backtrader.strategies.StopHuntPort import StopHuntPort
from backtrader.strategies.LiquidityImbalancePort import LiquidityImbalancePort
from backtrader.strategies.SpoofingPort import SpoofingPort
# BTQ DCA Strategy based on your enhanced indicators


if __name__ == '__main__':
    try:
        backtest(
            LiquidityImbalancePort,
            coin='BTC',
            collateral='USDT',
            start_date="2020-09-28",
            end_date="2023-06-23",
            interval="1m",
            init_cash=1000,
            plot=True,
            quantstats=False
        )
    except Exception as e:
        print(f"An error occurred: {e}")
        import traceback
        traceback.print_exc()