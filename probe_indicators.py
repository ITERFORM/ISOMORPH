"""probe_indicators.py — engine indicator arrays vs numpy replay; alignment check."""
import sys; sys.path.insert(0,'dependencies')
import polars as pl, numpy as np
from backtrader import bt

df = pl.read_parquet(".daedalus/btc_6m_ccxt.parquet")
N=len(df)

class Probe(bt.Strategy):
    params=(('sma_period',30),('adx_period',20))
    def __init__(self):
        self.sma=bt.ind.SMA(period=self.p.sma_period)
        self.adx=bt.ind.ADX(period=self.p.adx_period)
    def next(self): pass

cerebro = bt.Cerebro(stdstats=False, runonce=True)
cerebro.adddata(bt.feeds.PolarsData(dataname=df))
cerebro.addstrategy(Probe)
res=cerebro.run()[0]
def arr(x): return np.asarray([v if isinstance(v,(int,float)) and v==v else np.nan for v in list(x.array)],float)
sma_e=arr(res.sma); adx_e=arr(res.adx)

close=df["close"].to_numpy().astype(float); high=df["high"].to_numpy().astype(float); low=df["low"].to_numpy().astype(float)

def sma_np(x,p):
    out=np.full(len(x),np.nan); c=np.cumsum(x)
    for i in range(p-1,len(x)): out[i]=(c[i]-(c[i-p] if i>=p else 0.0))/p
    return out
sma_np_arr=sma_np(close,30)

def adx_np(h,l,cp,period):
    n=len(cp); tr=np.zeros(n); plus=np.zeros(n); minus=np.zeros(n)
    for i in range(1,n):
        tr[i]=max(h[i]-l[i],abs(h[i]-cp[i-1]),abs(l[i]-cp[i-1]))
        up=h[i]-h[i-1]; dn=l[i-1]-l[i]
        plus[i]=up if (up>dn and up>0) else 0.0; minus[i]=dn if (dn>up and dn>0) else 0.0
    def rma(x,p,seed):
        out=np.full(n,np.nan); out[seed]=x[1:seed+1].mean()
        for i in range(seed+1,n): out[i]=(out[i-1]*p+x[i])/(p+1)
        return out
    trma=rma(tr,period,period); pma=rma(plus,period,period); mma=rma(minus,period,period)
    dx=np.full(n,np.nan)
    for i in range(period,n):
        if trma[i]>0:
            px=100*pma[i]/trma[i]; mx=100*mma[i]/trma[i]
            dx[i]=100*abs(px-mx)/(px+mx) if (px+mx)>0 else 0.0
    return rma(dx,period,2*period)

adx_np_arr=adx_np(high,low,cp:=close,20)

def cmp(name,e,ref):
    m=min(len(e),len(ref)); ee=e[:m]; rr=ref[:m]
    fa=np.isfinite(rr)&np.isfinite(ee); d=np.abs(ee[fa]-rr[fa])
    rel=(d/np.maximum(np.abs(rr[fa]),1)).max() if fa.any() else float('nan')
    print("%s finite=%d/%d rel_max %.4g"%(name,int(fa.sum()),m,rel))

cmp("SMA30 engine vs numpy", sma_e, sma_np_arr)
for k in (0, 18, 20, 38, 39, 40):
    if N-k <= 0: continue
    cmp("ADX20 engine vs numpy (e shifted by %d)"%k, adx_e[k:], adx_np_arr[:N-k])
