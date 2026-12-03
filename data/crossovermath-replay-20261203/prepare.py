from pathlib import Path
from datetime import date,datetime
from concurrent.futures import ThreadPoolExecutor
import requests,zipfile,io,csv,re,json,collections
from stock_agents.storage.warehouse import connect
from stock_agents.sources.nse import EQUITY_SERIES
import pandas as pd
folder=Path(__file__).resolve().parent
start='2026-10-21'; anchor='2026-11-18'
def download(entry):
 key,url=entry
 p=folder/key
 if not p.exists():
  r=requests.get(url,timeout=25,headers={'User-Agent':'Mozilla/5.0','Referer':'https://www.nseindia.com/'});r.raise_for_status();p.write_bytes(r.content)
 return key
urls={'prior-members.csv':'https://raw.githubusercontent.com/aditya-jha/nse-historical-membership/main/index_history/data/index_membership_history.csv','CML76967.pdf':'https://nsearchives.nseindia.com/content/circulars/CML76967.pdf'}
for a,b in [('27-08-2025','31-12-2025'),('01-01-2026','30-04-2026'),('01-05-2026','30-09-2026'),('01-10-2026','02-12-2026')]:
 urls['actions-'+a+'.json']='https://www.nseindia.com/api/corporates-corporateActions?index=equities&from_date='+a+'&to_date='+b
with ThreadPoolExecutor(5) as p: list(p.map(download,urls.items()))
(folder/'sources.json').write_text(json.dumps(dict(urls,**{c:'https://stockviz.github.io/reports01/index/analysis/rp-'+c+'.html' for c in ['NIFTY100','NIFTY500']}),indent=2))
with connect(read_only=True) as c:
 base={code:set(c.execute("select ticker from index_membership where index_code=? and joined_on<=? and known_on<=? and (left_on is null or left_on>?)",[code,anchor,anchor,anchor]).scalars()) for code in ['NIFTY100','NIFTY500']}
 ids=dict(c.execute("select ticker,isin from symbology").all())
prior=list(csv.DictReader((folder/'prior-members.csv').read_text('utf-8-sig').splitlines()))
for code,n in [('NIFTY100','Nifty 100'),('NIFTY500','Nifty 500')]:
 historical={x['symbol'] for x in prior if x['index_name']==n and x['valid_from']<=start and (not x['valid_to'] or x['valid_to']>start)}
 assert base[code]-historical == ({'MSUMI','DUMMYHEG'} if code=='NIFTY500' else set()) and not historical-base[code]
out=[]
for code,stocks in base.items():
 for t in sorted(stocks):
  out.append([code,t,'2026-10-23' if t=='ICICILIFE' else start,anchor])
 if code=='NIFTY500':out.append([code,'ICICIPRULI',start,'2026-10-23'])
pd.DataFrame(out,columns=['index_code','ticker','joined_on','left_on']).to_csv(folder/'membership.csv',index=False)
stocks=base['NIFTY500']|{'HEGRAPHITE','ICICIPRULI'}
validids={v:k for k,v in ids.items() if v and k in stocks}
records=[];issues=[];actions=[]
for fn in sorted((folder/'bhav').glob('*.zip')):
 d=fn.stem
 with zipfile.ZipFile(fn) as z, z.open(z.namelist()[0]) as f:
  seen=set()
  for row in csv.DictReader(io.TextIOWrapper(f,encoding='utf-8-sig')):
   if row['SctySrs'] not in EQUITY_SERIES or int(row['TtlTradgVol'])<=0:continue
   native=row['TckrSymb']; isin=row['ISIN']; t=native if native in stocks else validids.get(isin)
   if not t:continue
   if t in seen: issues.append((d,t,'duplicate',native));continue
   vals=[float(row[k]) for k in ('OpnPric','HghPric','LwPric','ClsPric')]
   o,h,l,cl=vals
   if min(vals)<=0 or not l<=min(o,cl)<=max(o,cl)<=h:raise ValueError((d,t,vals))
   seen.add(t);records.append((d,t,native,isin,*vals,int(row['TtlTradgVol']),float(row['PrvsClsgPric'] or 0)))
df=pd.DataFrame(records,columns='date ticker native isin open high low close volume prev'.split())
df.to_csv(folder/'exchange-bars.csv.gz',index=False)
for name in urls:
 if name.startswith('actions-'):
  for a in json.loads((folder/name).read_bytes()):
   t=a['symbol']
   if t not in stocks: t=validids.get(a['isin'])
   if t:
    actions.append((datetime.strptime(a['exDate'],'%d-%b-%Y').date().isoformat(),t,a['symbol'],a['isin'],a['subject']))
pd.DataFrame(actions,columns=['date','ticker','native','isin','subject']).drop_duplicates().sort_values(['ticker','date']).to_csv(folder/'actions.csv',index=False)
print('bars',len(df),'conflicts',issues[:20])
print('N100 coverage',df[(df.date>=start)&df.ticker.isin(base['NIFTY100'])].groupby('date').ticker.nunique().value_counts().to_dict())
print('history identity changes',df[df.ticker.isin(base['NIFTY100'])].groupby('ticker').isin.nunique().loc[lambda x:x>1].to_dict())
print('prestart actions',len(actions));

