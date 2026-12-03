from pathlib import Path
import json,pandas as pd
f=Path(__file__).resolve().parent
p=f/'basis.py'
s=p.read_text('utf-8-sig')
mark="  # Where no vendor series exists,"
if "HEGAM-adjustments.json" not in s:
 block="""  if t=='HEGAM':
   j=json.loads((f/'HEGAM-adjustments.json').read_bytes())['chart']['result'][0]
   assert j['meta']['symbol']=='HEGAM.NS'
   i=j['indicators']
   h=pd.DataFrame({'date':pd.to_datetime(j['timestamp'],unit='s',utc=True).tz_convert('Asia/Kolkata').date.astype(str),'adj':i['adjclose'][0]['adjclose'],'vendor':i['quote'][0]['close']}).set_index('date').reindex(w.date)
   assert abs(h.vendor.to_numpy()/w.close.to_numpy()-1)[h.vendor.notna()].max()<.0001
   w['factor']=(h.adj/h.vendor).to_numpy()
"""
 p.write_text(s.replace(mark,block+mark),encoding='utf8')

