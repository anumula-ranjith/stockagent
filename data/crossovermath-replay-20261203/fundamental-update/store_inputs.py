from pathlib import Path
import io,pandas as pd,hashlib,json
from stock_agents.jobs.pipeline_stages import warehouse_writer
f=Path(__file__).resolve().parent
m=pd.read_csv(f/'fundamentals.csv.gz');s=pd.read_csv(f/'sectors.csv')
assert m.date.nunique()==20 and m.date.min()=='2026-10-21' and m.date.max()=='2026-11-17'
assert pd.read_csv(f/'coverage.csv').metrics.min()>0
s['date']=s.ticker.map(lambda x:'2026-10-23' if x=='ICICILIFE' else '2026-10-21')
with warehouse_writer() as c:
 c.exec_driver_sql('create temp table fund_stage(ticker text,day date,metric text,value float8,source text) on commit drop')
 c.exec_driver_sql('create temp table sector_stage(ticker text,industry text,sector text,day date) on commit drop')
 for tab,data in [('fund_stage',m[['ticker','date','metric','value','source']]),('sector_stage',s[['ticker','industry','sector','date']])]:
  stream=io.StringIO();data.to_csv(stream,header=False,index=False);stream.seek(0)
  with c.connection.driver_connection.cursor() as cur:cur.copy_expert('copy '+tab+' from stdin with (format csv)',stream)
 c.exec_driver_sql("""insert into classification(ticker,industry,sector,effective_date,known_date,source)
 select ticker,industry,sector,day,day,'amfi_portfolio_nse_sector_202609' from sector_stage on conflict do nothing""")
 c.exec_driver_sql("""insert into fundamentals_pit(ticker,metric,value,fiscal_period,effective_date,known_date,source)
 select ticker,metric,value,'replay:'||day::text,day,day,source from fund_stage on conflict(ticker,metric,fiscal_period,source) do update set value=excluded.value where fundamentals_pit.value is distinct from excluded.value""")
 assert c.exec_driver_sql("""select count(*) from sector_stage s join classification c on s.ticker=c.ticker and s.day=c.effective_date and s.day=c.known_date and s.sector=c.sector and s.industry=c.industry where c.source='amfi_portfolio_nse_sector_202609'""").scalar()==len(s)
 assert c.exec_driver_sql("""select count(*) from fund_stage s join fundamentals_pit p on s.ticker=p.ticker and s.day=p.effective_date and s.day=p.known_date and s.source=p.source and s.metric=p.metric and s.value=p.value and p.fiscal_period='replay:'||s.day::text""").scalar()==len(m)
print('verified',len(s),'classification rows;',len(m),'fundamental rows')
(f/'provenance.json').write_text(json.dumps(dict(sectors='https://www.motilaloswalmf.com/content/dam/motilal-mf/downloads/mf/month-end-portfolio/2026/oct/Scheme%20Portfolio%20Details%20September%202026.xlsx',sector_http_last_modified='Tue, 13 Oct 2026 05:16:28 GMT',taxonomy='https://nsearchives.nseindia.com/web/sites/default/files/inline-files/nse-indices_industry-classification-structure-2023-07.pdf',financials='https://www.nseindia.in/companies-listing/corporate-integrated-filing',pe='https://archives.nseindia.com/content/equities/peDetail/PE_DDMMYY.csv',corporate_actions='Prior replay dated NSE corporate-action archives',hindalco_identity_crosscheck='https://www.hindalco.com/media/press-releases/hindalco-results-q2fy27',fundamental_rows=len(m),sector_rows=len(s),input_hash=hashlib.sha256((f/'fundamentals.csv.gz').read_bytes()+(f/'sectors.csv').read_bytes()).hexdigest()),indent=2))

