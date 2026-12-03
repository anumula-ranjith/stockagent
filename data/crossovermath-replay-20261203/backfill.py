from pathlib import Path
import pandas as pd,io
from sqlalchemy import text
from stock_agents.jobs.pipeline_stages import warehouse_writer
f=Path(__file__).resolve().parent
b=pd.read_csv(f/'replay-bars.csv.gz')
assert b.factor.notna().all()
m=pd.read_csv(f/'membership.csv')
assert len(m)==602
assert not b.duplicated(['native','date']).any()
with warehouse_writer() as c:
 c.exec_driver_sql("CREATE TEMP TABLE raw_stage(ticker text,date date,open float8,high float8,low float8,close float8,volume bigint) ON COMMIT DROP")
 c.exec_driver_sql("CREATE TEMP TABLE membership_stage(index_code text,ticker text,joined_on date,left_on date) ON COMMIT DROP")
 with c.connection.driver_connection.cursor() as cur:
  for name,data in [('raw_stage',b[['native','date','open','high','low','close','volume']]),('membership_stage',m)]:
   stream=io.StringIO();data.to_csv(stream,index=False,header=False);stream.seek(0)
   cur.copy_expert("COPY "+name+" FROM STDIN WITH (FORMAT CSV)",stream)
 # A separate source preserves both the exchange's original EOD observations and
 # the existing vendor/ingestion timestamps. Raw archive rows carry no adjusted field.
 bars=c.exec_driver_sql("""INSERT INTO public.prices_daily(ticker,date,open,high,low,close,volume,source,known_date)
  SELECT ticker,date,open,high,low,close,volume,'nse_bhavcopy_archive',date FROM raw_stage
  ON CONFLICT (ticker,date,source) DO NOTHING""").rowcount
 count=c.exec_driver_sql("""SELECT count(*) FROM raw_stage t JOIN public.prices_daily p USING (ticker,date)
  WHERE source='nse_bhavcopy_archive' AND (p.open,p.high,p.low,p.close,p.volume,p.known_date)=(t.open,t.high,t.low,t.close,t.volume,t.date)""").scalar()
 assert count==len(b),(count,len(b))
 members=c.exec_driver_sql("""INSERT INTO index_membership(index_code,ticker,joined_on,left_on,known_on)
  SELECT index_code,ticker,joined_on,left_on,joined_on FROM membership_stage ON CONFLICT DO NOTHING""").rowcount
 assert c.exec_driver_sql("""select count(*) from membership_stage m join index_membership i using (index_code,ticker,joined_on) where i.left_on=m.left_on and i.known_on=m.joined_on""").scalar()==len(m)
 # The exchange listing and the dated constituent change both identify November 27.
 c.exec_driver_sql("""INSERT INTO index_membership VALUES ('NIFTY500','HEGRAPHITE','2026-11-27','2026-12-01','2026-11-27') ON CONFLICT DO NOTHING""")
 c.exec_driver_sql("""UPDATE index_membership SET left_on='2026-11-27' WHERE index_code='NIFTY500' and ticker='DUMMYHEG' and joined_on='2026-11-20' and left_on='2026-12-01'""")
print('verified bars',count,'new bars',bars,'new pre-Nov18 membership intervals',members,flush=True)
