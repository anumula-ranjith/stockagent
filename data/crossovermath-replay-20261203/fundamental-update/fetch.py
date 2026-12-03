from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json,csv,requests,time,xml.etree.ElementTree as ET
f=Path(__file__).resolve().parent
top={r['ticker'] for r in csv.DictReader((f.parent/'membership.csv').open()) if r['index_code']=='NIFTY100'}
headers={'User-Agent':'Mozilla/5.0','Referer':'https://www.nseindia.com/'}
def get(url,**kw):
 last=None
 for i in range(3):
  try:
   r=requests.get(url.replace('nsearchives.nseindia.in','nsearchives.nseindia.com') if i!=1 else url,timeout=17,headers=headers,**kw);r.raise_for_status();return r
  except requests.RequestException as e:last=e
 raise last
filings=[]
for q in ['30-Jun-2025','30-Sep-2025','31-Mar-2026','30-Jun-2026','30-Sep-2026']:
 p=f/(q+'.json')
 if not p.exists():
  r=get('https://www.nseindia.in/api/integrated-filing-results',params=dict(index='equities',type='Integrated Filing- Financials',page=1,size=10000,period_ended=q))
  j=r.json();assert len(j['data'])>=2500;p.write_bytes(r.content)
 rows=[x for x in json.loads(p.read_bytes())['data'] if x['symbol'] in top|{'ZOMATO','TATAMOTORS','LTIM'} and x['xbrl'] and x['broadcast_Date'] and datetime.strptime(x['broadcast_Date'],'%d-%b-%Y %H:%M:%S')<datetime(2026,11,18)]
 for t in {r['symbol'] for r in rows}:
  sub=[r for r in rows if r['symbol']==t]
  # Until consolidated figures are disclosed prefer the last disclosed consolidated quarter.
  choices=[r for r in sub if (r['consolidated'] or '').lower()=='consolidated'] or sub
  filings+=choices
def download(r):
 p=f/'filings'/(r['seq_Id']+'.xml')
 try:
  if not p.exists():
   b=get(r['xbrl']).content;root=ET.fromstring(b);assert root.tag.endswith('xbrl');p.write_bytes(b)
  return None
 except Exception as e:return (r['symbol'],r['seq_Id'],str(e)[:140])
(f/'filings.json').write_text(json.dumps(filings))
with ThreadPoolExecutor(9) as ex:
 errors=[v for v in ex.map(download,filings) if v]
print('filings',len(filings),'errors',errors,flush=True)


