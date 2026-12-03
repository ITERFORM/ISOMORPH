import importlib
mods = """aLcas_Strend_ASI Aligator_supertrend BBands_PSAR Vumanchu_B DCA_QQE_Example_backtesting SMA_Cross_MESAdaptive_Prime pancakeswap_dca_marketmaker DonchianRegimeBreakout PotatoHarvesterPro_BTQuant Vumanchu_A QQE_Hullband_VolumeOsc DegenerativeLeverageScalp Order_Chain_Kioseff_Trading SineWeightZeroLagQQEVolMesaAdaptive StagedConvergenceStrategy OrderChain ST_RSX_ASI MACD_ADX NearestNeighbors_RationalQuadraticKernel SMA_Cross_Simple SuperTrend_Scalp""".split()
bad = []
for m in mods:
    try:
        importlib.import_module('backtrader.strategies.' + m)
    except Exception as e:
        bad.append((m, type(e).__name__, str(e)[:150]))
print('TOTAL', len(mods), 'OK', len(mods) - len(bad), 'FAIL', len(bad))
for m, t, e in bad:
    print('FAIL', m, t, e)
