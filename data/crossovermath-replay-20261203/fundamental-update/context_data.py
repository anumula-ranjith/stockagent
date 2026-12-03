from pathlib import Path
import csv,re,json,requests,openpyxl,pandas as pd
from concurrent.futures import ThreadPoolExecutor
from datetime import date
f=Path(__file__).resolve().parent
sectors={
'Chemicals':'Chemicals & Petrochemicals|Fertilizers & Agrochemicals','Construction Materials':'Cement & Cement Products','Metals & Mining':'Ferrous Metals|Non - Ferrous Metals|Diversified Metals|Minerals & Mining|Metals & Minerals Trading',
'Automobile and Auto Components':'Automobiles|Auto Components','Consumer Durables':'Consumer Durables','Textiles':'Textiles & Apparels','Media Entertainment & Publication':'Entertainment','Realty':'Realty','Consumer Services':'Leisure Services|Other Consumer Services|Retailing',
'Oil Gas & Consumable Fuels':'Gas|Oil|Petroleum Products|Consumable Fuels','Fast Moving Consumer Goods':'Agricultural Food & other Products|Beverages|Cigarettes & Tobacco Products|Food Products|Personal Products|Household Products|Diversified FMCG',
'Financial Services':'Finance|Banks|Capital Markets|Insurance|Financial Technology (Fintech)','Healthcare':'Pharmaceuticals & Biotechnology|Healthcare Services|Healthcare Equipment & Supplies','Construction':'Construction','Capital Goods':'Aerospace & Defense|Agricultural, Commercial & Construction Vehicles|Electrical Equipment|Industrial Manufacturing|Industrial Products',
'Information Technology':'IT - Software|IT - Services','Services':'Transport Services|Transport Infrastructure|Commercial Services & Supplies','Telecommunication':'Telecom - Services|Telecom - Equipment & Accessories','Power':'Power','Diversified':'Diversified'}
lookup={industry:sector for sector,ss in sectors.items() for industry in ss.split('|')}
w=openpyxl.load_workbook(f/'sept.xlsx',read_only=True,data_only=True)
industries={r[2]:r[3] for r in w['YO18'].values if isinstance(r[2],str) and r[2].startswith('IN')}
bucket=None
for r in w['YO18'].values:
 if r[0] in ('(a)','(b)','(c)','(d)'):bucket=r[1]
 if bucket=='REIT' and r[2] in industries and not industries[r[2]]:industries[r[2]]='Real Estate Investment Trusts'
lookup['Real Estate Investment Trusts']='Realty'
bars=pd.read_csv(f.parent/'replay-bars.csv.gz')
bars=bars[bars.date.between('2026-10-21','2026-11-17')]
rows=bars[['ticker','isin']].drop_duplicates().copy();rows['industry']=rows['isin'].map(industries);rows['sector']=rows.industry.map(lookup)
assert rows.sector.notna().all(),rows[rows.sector.isna()]
rows.to_csv(f/'sectors.csv',index=False)
def download(d):
 dt=date.fromisoformat(d);filename='PE_'+dt.strftime('%d%m%y')+'.csv';p=f/filename
 for host in ['archives.nseindia.com','nsearchives.nseindia.com','nsearchives.nseindia.in']:
  if p.exists() and b'SYMBOL P/E' in p.read_bytes()[:100]:return
  try:
   r=requests.get('https://'+host+'/content/equities/peDetail/'+filename,timeout=10,headers={'User-Agent':'Mozilla/5.0'})
   if r.ok and b'SYMBOL P/E' in r.content[:100]:p.write_bytes(r.content);return
  except requests.RequestException:pass
 print('no dated PE file',d)
with ThreadPoolExecutor(5) as p:list(p.map(download,sorted(bars.date.unique())))
print('classification',len(rows),'ISINs',rows['isin'].nunique(),'industries',rows.industry.nunique(),'sectors',rows.sector.nunique(),flush=True)

