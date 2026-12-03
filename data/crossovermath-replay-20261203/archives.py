from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
import requests,zipfile,io,hashlib,csv,time
from stock_agents.storage.warehouse import connect
folder=Path(__file__).resolve().parent
with connect(read_only=True) as c:
 days=c.execute("select distinct date from prices_daily where date between '2025-08-27' and '2026-12-02' and volume>0 order by 1").scalars().all()
def fetch(day):
 url=f"https://nsearchives.nseindia.com/content/cm/BhavCopy_NSE_CM_0_0_0_{day:%Y%m%d}_F_0000.csv.zip"
 path=folder/'bhav'/f"{day}.zip"
 for k in range(3):
  try:
   payload=path.read_bytes() if path.exists() else requests.get(url,timeout=18,headers={'User-Agent':'Mozilla/5.0'}).content
   with zipfile.ZipFile(io.BytesIO(payload)) as z:
    assert len(z.namelist())==1
    with z.open(z.namelist()[0]) as f:
     row=next(csv.DictReader(io.TextIOWrapper(f,encoding='utf-8-sig')))
     assert row['TradDt']==day.isoformat()
   if not path.exists(): path.write_bytes(payload)
   return (day,url,hashlib.sha256(payload).hexdigest(),'')
  except Exception as exc: error=str(exc)
 return(day,url,'',error)
with ThreadPoolExecutor(6) as p:
 with (folder/'price-archives.csv').open('w',newline='') as f:
  writer=csv.writer(f);writer.writerow(['session','url','sha256','error'])
  for i,row in enumerate(p.map(fetch,days)):
   writer.writerow(row);f.flush()
   if row[-1] or i%50==0: print(i,row[0],row[-1],flush=True)
print("finished",len(days),flush=True)
