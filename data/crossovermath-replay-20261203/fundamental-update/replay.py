from pathlib import Path
from datetime import date
import json,io,sys,os
import numpy as np,pandas as pd
from sqlalchemy import text
from stock_agents.storage.warehouse import Warehouse
from stock_agents.jobs.queue import sync_engine
from stock_agents.api.strategies import company_names
from stock_agents.api.screener import History,ema
from stock_agents.engine.strategies import scan,StrategyConfig
from stock_agents.engine.ranker_inputs import MEMBERS
from fastapi.encoders import jsonable_encoder
f=Path(__file__).resolve().parent
sf=f/'sessions';sf.mkdir(exist_ok=True)
bars=pd.read_csv(f.parent/'replay-bars.csv.gz')
days=sorted(d for d in bars.date.unique() if d>='2026-10-21')
assert len(days)==30
sid='40ef63ed-8c5d-41fc-b000-3203d3f0a05a'
with sync_engine().connect() as db:
 c=Warehouse(db)
 cfg=StrategyConfig.model_validate(c.execute("select config from strategies where id=?",[sid]).scalar())
 assert cfg.signal_mode=='both_with_today' and cfg.top_combined==30 and cfg.screen.index_code=='NIFTY100'
 # One session-local table holds the adjusted observations for the report. All
 # other ranker inputs are the application's own historical, date-filtered tables.
 db.exec_driver_sql("create temp table archive_inputs(ticker text,date date,open float8,high float8,low float8,close float8,volume bigint,factor float8)")
 with db.connection.driver_connection.cursor() as cur:
  stream=io.StringIO();bars[['ticker','date','open','high','low','close','volume','factor']].to_csv(stream,header=False,index=False);stream.seek(0)
  cur.copy_expert("COPY archive_inputs FROM STDIN WITH (FORMAT CSV)",stream)
 db.exec_driver_sql("create unique index on archive_inputs(ticker,date)")
 db.exec_driver_sql("analyze archive_inputs")
 db.exec_driver_sql("create temp table reference_day(day date)")
 db.exec_driver_sql("""create temp view prices_daily as
 with aligned as (select case when t.ticker='ICICIPRULI' and d.day>=date '2026-10-23' then 'ICICILIFE' else t.ticker end as symbol,t.* from archive_inputs t cross join reference_day d where t.date<=d.day),
 anchor as (select distinct on (symbol) symbol,factor from aligned order by symbol,date desc)
 select t.symbol as ticker,t.date,t.date known_date,t.open,t.high,t.low,t.close,t.close*(t.factor/a.factor) adj_close,t.volume,'nse_bhavcopy'::text as source from aligned t join anchor a using(symbol)""")
 for i,d in enumerate(days):
  if i%int(sys.argv[2])!=int(sys.argv[1]):continue
  path=sf/(d+'.json')
  if path.exists():continue
  day=date.fromisoformat(d)
  c.execute('delete from reference_day');c.execute('insert into reference_day values (?)',[day])
  pool=pd.Index(sorted(x[0] for x in c.execute(MEMBERS,[day]*3)),name='ticker')
  observed=bars[bars.date<=d].copy()
  if d>='2026-10-23':observed.loc[observed.ticker=='ICICIPRULI','ticker']='ICICILIFE'
  observed=observed[observed.ticker.isin(pool)].sort_values(['ticker','date'])
  observed['scale']=observed.factor/observed.groupby('ticker').factor.transform('last')
  observed['date']=pd.to_datetime(observed.date)
  def wide(col):return observed.pivot(index='date',columns='ticker',values=col).reindex(columns=pool)
  raw=wide('close');scale=wide('scale')
  h=History(pool,raw*scale,wide('high')*scale,wide('low')*scale,raw,open=wide('open')*scale,volume=wide('volume'),latest_sources={t:'nse_bhavcopy' for t in pool})
  result=company_names(c,scan(c,h,cfg))
  assert result['asof']==d and result['ranking_available']==100 and result['priced']==30 and len(result['ranked_universe'])==30,(d,result['ranking_available'],result['priced'])
  cols=[r['ticker'] for r in result['ranked_universe']]; prices=h.close[cols]
  ed=ema(prices,9)-ema(prices,21);macd=ema(prices,12)-ema(prices,26);md=macd-ema(macd,9)
  # Independently check every shortlist name and the exact date of each last cross.
  assert ed.tail(4).notna().all().all() and md.tail(5).notna().all().all()
  latest={r['ticker']:r for r in result['rows']}
  for t in cols:
   def lastcross(x,n):
    for j in range(-1,-n-1,-1):
     if x[t].iloc[j]>0 and x[t].iloc[j-1]<=0:return x.index[j].date().isoformat()
   e=lastcross(ed,3);m=lastcross(md,4)
   hit=e and m and d in (e,m) and ed[t].iloc[-1]>0 and md[t].iloc[-1]>0
   assert bool(hit)==(t in latest)
   if hit:assert latest[t]['ema_crossover_date']==e and latest[t]['macd_crossover_date']==m and latest[t]['signal']=='extreme_buy'
  tmp=path.with_suffix('.tmp');tmp.write_text(json.dumps(jsonable_encoder(result),allow_nan=False),encoding='utf8');os.replace(tmp,path)
  print(d,'30 priced;',len(latest),'matches',flush=True)

