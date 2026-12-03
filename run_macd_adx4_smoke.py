"""Smoke runner for the Enhanced_MACD_ADX4 prototype driver (v1 line).
Wraps testing_optuna_newmacd.py without touching it: own window, trial count, study name.

Must be started with PYTHONPATH=/home/alca/projects/PubBTQuant/dependencies (the
PubBTQuant backtrader fork); a .pth hack inside this file would be too late
because sys.path is built at interpreter startup."""
import os
import sys

sys.path.insert(0, "/home/alca/projects/PubBTQuant/optuna")
import testing_optuna_newmacd as drv

SMOKE = [("2020-09-28", "2020-12-31"), ("2022-05-28", "2022-08-31")]

def run_smoke(n_trials=8):
    specs = [
        drv.DataSpec("BTC", interval="1m", ranges=SMOKE),
        drv.DataSpec("ETH", interval="1m", ranges=SMOKE),
    ]
    # in-memory storage only: storage_string stays None -> never touches the MSSQL Optuna DB
    study, best = drv.optimize(
        strategy_class=drv.StrategyClass,
        specs=specs,
        n_trials=n_trials,
        n_jobs=1,
        storage_string=None,
        study_name="SMOKE_Enhanced_MACD_ADX4_2026_10_15",
        seed=42,
    )
    print("BEST VALUE:", round(study.best_value, 4))
    attrs = getattr(study.best_trial, "user_attrs", {})
    print("TRADES:", attrs.get("trades"), "RETURN:", round(attrs.get("total_return", 0), 4))
    return study.best_value

if __name__ == "__main__":
    run_smoke(int(os.environ.get("SMOKE_TRIALS", "8")))
