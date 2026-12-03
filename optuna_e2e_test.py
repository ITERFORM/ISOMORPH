"""E2E test: Optuna study against the ThinkPad MSSQL OptunaBT db.
Creates a throwaway study, runs 3 trials, reads them back, deletes the study.
"""
import urllib.parse

import optuna
from backtrader.dontcommit import server, username, password, driver, optuna_database

driver_raw = driver.strip("{}")
url = (
    f"mssql+pyodbc://{username}:{urllib.parse.quote_plus(password)}@{server}/{optuna_database}"
    f"?driver={urllib.parse.quote_plus(driver_raw)}&TrustServerCertificate=yes"
)
print("storage URL:", url.split("@")[0] + "@***")

STUDY = "daedalus_e2e_test"
storage = optuna.storages.RDBStorage(url=url, engine_kwargs={"pool_pre_ping": True})

study = optuna.create_study(study_name=STUDY, storage=storage, direction="minimize")

def objective(trial):
    x = trial.suggest_float("x", -10, 10)
    return (x - 2) ** 2

study.optimize(objective, n_trials=3)

s = optuna.load_study(study_name=STUDY, storage=storage)
print("trials:", len(s.trials))
for t in s.trials:
    print(f"  #{t.number} state={t.state.name} params={t.params} value={t.value}")
print("best:", s.best_trial.params, "->", s.best_trial.value)

storage.delete_study(storage.get_study_id_from_name(STUDY))
import pyodbc
conn = pyodbc.connect(
    f"DRIVER={driver};SERVER={server};DATABASE={optuna_database};"
    f"UID={username};PWD={password};TrustServerCertificate=yes;"
)
cur = conn.cursor()
cur.execute("SELECT study_id, study_name FROM studies")
print("studies after cleanup:", cur.fetchall())
print("E2E OK")
