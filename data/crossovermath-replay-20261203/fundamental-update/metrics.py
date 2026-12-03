from pathlib import Path
from datetime import datetime,date,time
from collections import defaultdict,Counter
import csv,xml.etree.ElementTree as ET,math,json,re
import pandas as pd
from stock_agents.ingest.alternate_factors import cash_dividend
f=Path(__file__).resolve().parent
meta=json.loads((f/'filings.json').read_bytes())
b=pd.read_csv(f.parent/'replay-bars.csv.gz')
b=b[b.date.between('2026-10-21','2026-11-17')]
top=set(pd.read_csv(f.parent/'membership.csv').query("index_code=='NIFTY100'").ticker)
ids=dict(zip(b.ticker,b['isin']))
sectors=dict(pd.read_csv(f/'sectors.csv')[['ticker','sector']].values)
special={'ZOMATO':'ETERNAL','TATAMOTORS':'TMPV','LTIM':'LTM'}
actions=defaultdict(list)
for p in f.parent.glob('actions-??-??-????.json'):
 for a in json.loads(p.read_bytes()):actions[special.get(a['symbol'],a['symbol'])].append(a)
shareactions={t:[datetime.strptime(a['exDate'],'%d-%b-%Y').date().isoformat() for a in ev if re.search('demerger|split|bonus|rights|amalgamation|sub-div',a['subject'],re.I)] for t,ev in actions.items()}
def tag(e):return e.tag.split('}')[-1]
def val(x,*keys):
 return next((x[k] for k in keys if k in x),None)
def ratio(a,b):return a/b if a is not None and b is not None and b>0 else None
def add(*args):return sum(args) if all(v is not None for v in args) else None
def neg(a):return -a if a is not None else None
fil=defaultdict(list);skipped=[]
for r in meta:
 t=special.get(r['symbol'],r['symbol'])
 root=ET.parse(f/'filings'/(r['seq_Id']+'.xml')).getroot()
 ident={tag(e):(e.text or '').strip() for e in root if e.get('contextRef')=='OneD' and tag(e) in ('Symbol','ISIN','DescriptionOfPresentationCurrency','NatureOfReportStandaloneConsolidated','ScripCode','NameOfTheCompany')}
 # This filing transposes two ISIN digits. BSE code, exchange symbol, issuer
 # name, and both consolidated totals agree with the issuer's 6 November release.
 matched=ident.get('ISIN','')[:9]==ids.get(t,'?')[:9]
 if r['seq_Id']=='211258' and ident.get('ScripCode')=='500440' and ident.get('Symbol')==t=='HINDALCO' and ident.get('NameOfTheCompany')=='HINDALCO INDUSTRIES LIMITED':
  reported={tag(e):e.text for e in root if e.get('contextRef')=='OneD'}
  assert reported['RevenueFromOperations']=='917080000000' and reported['ProfitLossForPeriod']=='75330000000'
  matched=True
 if t not in top or not matched or ident.get('DescriptionOfPresentationCurrency')!='INR':
  skipped.append((t,ident.get('ISIN'),ident.get('DescriptionOfPresentationCurrency')));continue
 periods={}
 for e in root:
  if tag(e)=='context' and e.get('id') in ['OneD','FourD','OneI','PY_I']:
   periods[e.get('id')]=tuple(n.text for n in e.iter() if tag(n) in ('instant','startDate','endDate'))
 contexts=defaultdict(dict)
 for e in root:
  ctx=e.get('contextRef')
  if ctx not in periods or e.get('unitRef','').upper() not in ('INR','INRPERSHARE','PURE'):continue
  try:
   v=float(e.text)
   if math.isfinite(v):contexts[ctx][tag(e)]=v
  except (TypeError,ValueError):pass
 by={}
 for ctx,period in periods.items():
  x=contexts[ctx]
  shares=ratio(val(x,'PaidUpValueOfEquityShareCapital','PaidUpEquityShareCapital'),val(x,'FaceValueOfEquityShareCapital','FaceValueOfShare'))
  pension='GrossPremiumIncome' in x
  bank='InterestOrDiscountOnAdvancesOrBills' in x
  rev=val(x,'RevenueFromOperations') if not (pension or bank) else val(x,'NetPremiumIncome') if pension else val(x,'Income')
  profit=val(x,'ProfitOrLossAttributableToOwnersOfParent','ProfitLossAfterTaxesMinorityInterestAndShareOfProfitLossOfAssociates','ProfitLossForPeriod','ProfitLossForThePeriod','ProfitLossAfterTaxAndExtraordinaryItems')
  eps=val(x,'DilutedEarningsLossPerShareFromContinuingAndDiscontinuedOperations','DilutedEarningsPerShareAfterExtraordinaryItems','BasicAndDilutedEPSAfterExtraordinaryItemsNetOfTaxExpenseForThePeriodNotToBeAnnualized')
  # Some filings contain zero placeholders for both profit-attribution fields.
  if profit==0 and val(x,'ProfitOrLossAttributableToNonControllingInterests')==0 and val(x,'ProfitLossForPeriod'):
   profit=x['ProfitLossForPeriod']
  # Check paid-up shares against an independent per-share identity. Large
  # divergences can reflect a malformed face value or a major capital change.
  if shares and profit and eps and profit/eps>0 and not .8<=shares/(profit/eps)<=1.2:shares=None
  eq=val(x,'EquityAttributableToOwnersOfParent','Equity','ShareholdersFunds')
  if (eq is None or eq==0) and val(x,'Equity') and not val(x,'NonControllingInterest'):eq=x['Equity']
  if eq is None:eq=add(val(x,'Capital'),val(x,'ReservesAndSurplus'))
  debt=add(val(x,'BorrowingsNoncurrent'),val(x,'BorrowingsCurrent'))
  cost=val(x,'FinanceCosts')
  pbt=val(x,'ProfitBeforeTax');oi=val(x,'OtherIncome')
  ebit=add(val(x,'RevenueFromOperations'),neg(val(x,'Expenses')),cost)
  capex=val(x,'PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities')
  fc=add(val(x,'CashFlowsFromUsedInOperatingActivities'),-abs(capex) if capex is not None else None)
  by[period]=dict(rev=rev,profit=profit,eps=eps,eq=eq,debt=debt,shares=shares,assets=val(x,'Assets'),ca=val(x,'CurrentAssets'),cl=val(x,'CurrentLiabilities'),ebit=ebit,interest=cost,fcf=fc)
 period=periods.get('OneD')
 if not period or len(period)!=2:continue
 stamp=max(datetime.strptime(r[k],'%d-%b-%Y %H:%M:%S') for k in ['broadcast_Date','creation_Date','revised_Date'] if r[k])
 fil[t].append(dict(period=period,end=period[1],by=by,stamp=stamp,basis=r['consolidated'],seq=r['seq_Id']))
print('parsed',sum(map(len,fil.values())),'excluded identity/currency',Counter(t for t,_,_ in skipped),flush=True)
def day_rows(t,d,price):
 # Only filings released by the session close may enter this day's ranking.
 point=datetime.combine(date.fromisoformat(d),time(15,30))
 known=sorted((x for x in fil[t] if x['stamp']<=point),key=lambda x:(x['end'],x['stamp']))
 if not known:return {},[]
 series={};refs=set()
 q=known[-1];basis=q['basis']
 for x in known:
  if x['basis']==basis:
   for period,fields in x['by'].items():
    if any(v is not None for v in fields.values()):series[period]=fields,x['seq']
 def field(key,k):
  if key not in series:return None
  fields,seq=series[key];v=fields.get(k)
  if v is not None:refs.add(seq)
  return v
 quarter=q['period']; end=quarter[-1]
 def prevyr(s):return str(int(s[:4])-1)+s[4:]
 prev=tuple(prevyr(s) for s in quarter)
 annual=next((p for p in sorted(series,reverse=True) if len(p)==2 and p[1]<=end and 360<=(date.fromisoformat(p[1])-date.fromisoformat(p[0])).days<=370),None)
 def ttm(key):
  if not annual:return None
  base=field(annual,key)
  if annual[1]==end:return base
  # Build a twelve-month total using equal periods on either side of a fiscal year.
  start=(date.fromisoformat(annual[1])+pd.Timedelta(days=1)).isoformat()
  ytd=(start,end)
  if end<=start or (date.fromisoformat(end)-date.fromisoformat(start)).days>365:return None
  v=add(base,field(ytd,key),neg(field(tuple(prevyr(s) for s in ytd),key)))
  return v
 def common_basis(start):return not any(start<a<=d for a in shareactions.get(t,[]))
 inst=next((p for p in sorted(series, reverse=True) if len(p)==1 and p[0]<=end and (field(p,'eq') or field(p,'assets'))),None)
 out={}
 def put(k,v):
  if v is not None and math.isfinite(v):out[k]=float(v)
 rev=field(quarter,'rev');rev0=field(prev,'rev')
 if rev and rev0 and rev0>0:put('revenue_growth_yoy',rev/rev0-1)
 eps=field(quarter,'eps');eps0=field(prev,'eps')
 if eps is not None and eps0 and eps0>0 and common_basis(prev[1]):put('eps_growth_yoy',eps/eps0-1)
 sales=ttm('rev');income=ttm('profit');ebit=ttm('ebit')
 put('net_margin_ttm',ratio(income,sales))
 if sectors[t]!='Financial Services':
  put('operating_margin_ttm',ratio(ebit,sales));put('interest_coverage',ratio(ebit,ttm('interest')))
 share=field(quarter,'shares')
 if not common_basis(end):share=None
 cap=price*share if share and share>0 else None
 put('price_to_sales',ratio(cap,sales))
 if sectors[t]!='Financial Services':put('fcf_yield',ratio(ttm('fcf'),cap))
 if inst:
  eq=field(inst,'eq');put('price_to_book',ratio(cap,eq))
  put('current_ratio',ratio(field(inst,'ca'),field(inst,'cl')))
  if sectors[t]!='Financial Services':put('debt_equity',ratio(field(inst,'debt'),eq))
  if inst==(end,):
   for key,metric in [('eq','roe_ttm'),('assets','roa_ttm')]:
    total=add(field(inst,key),field((prevyr(end),),key));put(metric,ratio(income,total/2 if total else None))
 return out,sorted(refs)
recs=[];cov=[]
for d,g in b.groupby('date'):
 day=date.fromisoformat(d)
 p=f/('PE_'+day.strftime('%d%m%y')+'.csv')
 pe={} if not p.exists() else {r['SYMBOL'].strip():r['SYMBOL P/E'].strip() for r in csv.DictReader(p.read_text('utf-8-sig').splitlines())}
 for r in g.itertuples():
  obs={}
  try:
   v=float(pe.get(r.native,''));assert math.isfinite(v)
   if v>0:obs['pe_ttm']=v
  except (ValueError,AssertionError):pass
  dy=cash_dividend([a for a in actions.get(r.ticker,[]) if date.fromisoformat('2025-08-27')<=datetime.strptime(a['exDate'],'%d-%b-%Y').date()<=day],ids[r.ticker],day)
  if dy is not None:obs['dividend_yield']=dy/r.close
  for k,v in obs.items():recs.append([r.ticker,d,k,v,'nse_archived_pe' if k=='pe_ttm' else 'nse_archived_dividend_yield',''])
  if r.ticker in top:
   metrics,refs=day_rows(r.ticker,d,r.close)
   for k,v in metrics.items():recs.append([r.ticker,d,k,v,'nse_archived_filing','|'.join(refs)])
   cov.append([d,r.ticker,len(metrics),len(metrics)+len(obs)])
df=pd.DataFrame(recs,columns=['ticker','date','metric','value','source','filing_ids'])
assert not df.duplicated(['ticker','date','metric']).any()
df.to_csv(f/'fundamentals.csv.gz',index=False)
coverage=pd.DataFrame(cov,columns=['date','ticker','filing_metrics','metrics'])
assert len(coverage)==2000
coverage.to_csv(f/'coverage.csv',index=False)
print(coverage[['filing_metrics','metrics']].describe(),df.groupby('metric').size(),flush=True)


