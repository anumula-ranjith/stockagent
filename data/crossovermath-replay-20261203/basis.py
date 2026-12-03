from pathlib import Path
import pandas as pd, numpy as np,re,json
from stock_agents.sources.nse import parse_corporate_actions
from datetime import date,datetime
f=Path(__file__).resolve().parent
b=pd.read_csv(f/'exchange-bars.csv.gz');v=pd.read_csv(f/'vendor-warmup.csv.gz');a=pd.read_csv(f/'actions.csv')
m=pd.read_csv(f/'membership.csv')
n100=set(m.loc[m.index_code=='NIFTY100','ticker'])
# Forward factors are anchored at the last session before the reporting window.
# For any historical run divide each ticker's factors by its factor on the signal day.
b=b.merge(v,how='left',on=['ticker','date'],validate='one_to_one').sort_values(['ticker','date'])
warm=b.date<'2026-10-21';b['factor']=np.nan
b.loc[warm,'factor']=b.adj_close/b.vendor_close
# Retain the warehouse's verified alternative adjusted history for vendor gaps.
from stock_agents.storage.warehouse import connect
with connect(read_only=True) as c:
 other=pd.DataFrame(c.execute("select ticker,date,adj_close v,close raw from prices_daily where source='nse_bhavcopy' and adj_close>0 and date between '2025-08-27' and '2026-10-19'").mappings().all())
other.date=other.date.astype(str)
other=other.set_index(['ticker','date'])
events={}
for r in a[a.date>='2026-10-21'].itertuples():
 if r.subject.strip().lower()=='buy back': continue
 cash=re.match(r'^(?:Interim Dividend|Distribution)\s*-\s*R[se]\.?\s*([\d,.]+)\s*Per',r.subject,re.I)
 bonus=re.fullmatch(r'Bonus\s+(\d+):(\d+)',r.subject,re.I)
 if not cash and not bonus: raise ValueError(r)
 assert (r.ticker,r.date) not in events
 events[r.ticker,r.date]=('cash',float(cash[1].replace(',',''))) if cash else ('bonus',int(bonus[1])/int(bonus[2]))
fallback=[]
for t,g in b.groupby('ticker'):
 w=g.loc[g.date<'2026-10-21'].copy()
 if len(w):
  if t=='HEGAM':
   j=json.loads((f/'HEGAM-adjustments.json').read_bytes())['chart']['result'][0]
   assert j['meta']['symbol']=='HEGAM.NS'
   i=j['indicators']
   h=pd.DataFrame({'date':pd.to_datetime(j['timestamp'],unit='s',utc=True).tz_convert('Asia/Kolkata').date.astype(str),'adj':i['adjclose'][0]['adjclose'],'vendor':i['quote'][0]['close']}).set_index('date').reindex(w.date)
   assert abs(h.vendor.to_numpy()/w.close.to_numpy()-1)[h.vendor.notna()].max()<.0001
   w['factor']=(h.adj/h.vendor).to_numpy()
  # Where no vendor series exists, use same-security warehouse-adjusted NSE series.
  if not w.factor.notna().any():
   z=other.reindex(pd.MultiIndex.from_frame(w[['ticker','date']]))
   w['factor']=(z.v/z.raw).to_numpy()
  # For small gaps carry a verified factor only across a segment without an ex-date.
  ev=set(a.loc[a.ticker.eq(t),'date'])
  segment=w.date.isin(ev).cumsum()
  w['factor']=w.groupby(segment).factor.transform(lambda x:x.ffill().bfill())
  bad=w.factor.isna()
  if bad.any():
   fallback.append((t,int(bad.sum())))
   # Outside the ranked index, isolate unsupported warm-up observations.
   assert t not in n100,(t,w.loc[bad,'date'].tolist())
  anchor=w.factor.dropna()
  if len(anchor): b.loc[w.index,'factor']=w.factor/anchor.iloc[-1]
 run=1.
 for r in g[g.date>='2026-10-21'].itertuples():
  event=events.pop((t,r.date),None)
  if event:
   kind,value=event
   if kind=='cash':
    previous=g.loc[g.date<r.date,'close'].iloc[-1]
    assert abs(previous-r.prev)<max(.05,previous*.0002),(t,r.date,previous,r.prev)
    run/=1-value/previous
   else:run*=1+value
  b.at[r.Index,'factor']=run
assert not events,events
assert b[b.ticker.isin(n100)].factor.notna().all()
assert np.isfinite(b.loc[b.factor.notna(),'factor']).all() and b.factor.dropna().min()>0
print('unavailable warmup by ticker',fallback)
print('min N100 warmup',b[warm & b.ticker.isin(n100)].groupby('ticker').size().min())
b[['date','ticker','native','isin','open','high','low','close','volume','factor']].to_csv(f/'replay-bars.csv.gz',index=False)
