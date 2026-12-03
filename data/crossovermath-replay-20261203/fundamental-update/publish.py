from pathlib import Path
from datetime import date,datetime,timezone
from hashlib import sha256
import csv,json,io
from email.message import EmailMessage
from email.utils import make_msgid
from stock_agents.storage.warehouse import connect
from stock_agents.engine.strategies import StrategyConfig
from stock_agents.common.mail import deliver_message
f=Path(__file__).resolve().parent
sid='40ef63ed-8c5d-41fc-b000-3203d3f0a05a'
uid='b7763873-7664-4149-b242-068b9cb921e4'
sessions={p.stem:json.loads(p.read_bytes()) for p in sorted((f/'sessions').glob('*.json'))}
with (f.parent/'price-archives.csv').open() as file: expected=[r['session'] for r in csv.DictReader(file) if r['session']>='2026-10-21']
assert list(sessions)==expected and len(expected)==30
output=io.StringIO(newline=''); writer=csv.writer(output)
writer.writerow(['Signal date','Company','NSE ticker','Signal','EMA 9/21 crossover date','MACD/signal crossover date','Combined rank'])
lines=[];unique=set()
for day,result in sessions.items():
 assert day==result['asof'] and result['ranking_available']==100 and result['priced']==30
 for r in result['rows']:
  assert r['company_name'] and r['signal']=='extreme_buy' and day in [r['ema_crossover_date'],r['macd_crossover_date']]
  record=[day,r['company_name'],r['ticker'],'Extreme Buy',r['ema_crossover_date'],r['macd_crossover_date'],r['combined_rank']]
  writer.writerow(record);lines.append(record);unique.add(r['ticker'])
report=f/'CrossoverMath-updated-2026-10-21-to-2026-12-02.csv'
report.write_bytes(output.getvalue().encode('utf-8-sig'))
checksum=sha256((f.parent/'replay-bars.csv.gz').read_bytes()).hexdigest()
with connect() as c:
 strategy=c.execute("""select s.config,s.revision, s.email_recipient,u.email,u.email_verified from strategies s join users u on u.id=s.user_id where s.id=? and s.user_id=? and s.name='CrossoverMath' for update of s""",[sid,uid]).mappings().one()
 cfg=StrategyConfig.model_validate(strategy['config']);rev=cfg.fingerprint()
 assert strategy['revision']==rev=='4f35f371d7fbbb1984569583090c785575b380b370c643ac9480f92f5e814d21'
 recipient=strategy['email_recipient'] or strategy['email']
 assert strategy['email_verified'] and recipient.lower()==strategy['email'].lower()=='ranjith.a@goldenhillsindia.com'
 # Preserve the original scan payloads for audit before correcting this data window.
 before=sha256((rev+'|before-fundamental-and-sector-repair-20261203').encode()).hexdigest()
 existing=c.execute("select asof,result from strategy_batches where strategy_id=? and revision=? and asof between ? and ? for update",[sid,rev,expected[0],expected[-1]]).all()
 old=[d for d,r in existing if 'fundamental_input_hash' not in r.get('reconstruction',{})]
 if old:
  c.execute("""insert into strategy_batches(strategy_id,revision,asof,config,result,saved_at,emailed_at,email_error)
   select strategy_id,?,asof,config,result,saved_at,emailed_at,email_error from strategy_batches
   where strategy_id=? and revision=? and asof=any(?) on conflict do nothing""",[before,sid,rev,old])
  assert c.execute("""select count(*) from strategy_batches a join strategy_batches b on a.strategy_id=b.strategy_id and a.asof=b.asof and a.result=b.result where a.strategy_id=? and a.revision=? and b.revision=? and a.asof=any(?)""",[sid,rev,before,old]).scalar()==len(old)
 for day,r in sessions.items():
  r['reconstruction']={'source':'NSE final daily exchange files','run_date':'2026-12-03','archive_sha256':checksum,'ranker_factors':'available as of signal session','fundamental_input_hash':json.loads((f/'provenance.json').read_text())['input_hash']}
  c.execute("""insert into strategy_batches(strategy_id,revision,asof,config,result) values (?,?,?,cast(? as jsonb),cast(? as jsonb)) on conflict(strategy_id,revision,asof) do update set result=excluded.result,saved_at=now() where strategy_batches.result is distinct from excluded.result""",[sid,rev,date.fromisoformat(day),cfg.model_dump_json(),json.dumps(r,allow_nan=False)])
 stored=c.execute("""select asof,result from strategy_batches where strategy_id=? and revision=? and asof between ? and ? order by asof""",[sid,rev,expected[0],expected[-1]]).all()
 assert len(stored)==30 and all(r==sessions[str(d)] for d,r in stored)
print('saved and verified',len(stored),'sessions,',len(lines),'signals,',len(unique),'companies',flush=True)
msg=EmailMessage()
msg['Subject']='Updated CrossoverMath | '+str(len(lines))+' Extreme Buy signals | 21 Oct to 2 Dec 2026'
msg['To']=recipient
msg['Message-ID']=make_msgid()
body=[f'CrossoverMath found {len(lines)} Extreme Buy signals across {len(unique)} companies from 21 October through 2 December 2026. The scan covered 30 completed NSE trading sessions, including the 8 November Muhurat session. It ranked the Nifty 100 each day and checked all 30 shortlisted companies each time (900 company-session checks).','','Signal date | Company (NSE ticker) | EMA 9/21 crossover | MACD/signal crossover']
for d,name,t,signal,e,m,rank in lines:body.append(f'{d} | {name} ({t}) | {e} | {m}')
body+=['','Every row is an Extreme Buy under the saved rule. The EMA crossed within three trading sessions and MACD within four, at least one crossed on the signal date, and both remained bullish at the close. The CSV includes the daily Combined rank.','','For the 20 sessions before 18 November, each of the 100 stocks had a dated sector classification and at least one verified fundamental measure. The backfill covers up to 14 measures per stock and session, using NSE financial filings, exchange P/E reports and dividends. The rankings use the available factors on each date. Historical analyst forecasts were outside the recovered data.']
with (f.parent/'CrossoverMath-2026-10-21-to-2026-12-02.csv').open(encoding='utf-8-sig') as prior_report:
 previous={(r['Signal date'],r['NSE ticker']) for r in csv.DictReader(prior_report)}
current={(r[0],r[2]) for r in lines}
change=f'Compared with the prior report, {len(current-previous)} signals were added, {len(previous-current)} no longer matched, and {len(previous & current)} matched again.'
body[0]+=' '+change
if current-previous: body[0]+=' Added: '+', '.join(t+' ('+d+')' for d,t in sorted(current-previous))+'.'
if previous-current: body[0]+=' Dropped: '+', '.join(t+' ('+d+')' for d,t in sorted(previous-current))+'.'
msg.set_content('\n'.join(body))
from html import escape
header='<tr>'+''.join('<th scope="col" align="left">'+label+'</th>' for label in ['Signal date','Company (NSE ticker)','EMA crossover','MACD crossover'])+'</tr>'
rows=''.join('<tr>'+''.join('<td>'+escape(str(cell))+'</td>' for cell in [day,name+' ('+ticker+')',ed,md])+'</tr>' for day,name,ticker,signal,ed,md,rank in lines)
html='<html><body><h2>CrossoverMath</h2><p>'+escape(body[0])+'</p><table cellpadding="6" cellspacing="0" border="1"><thead>'+header+'</thead><tbody>'+rows+'</tbody></table><p>'+escape(body[-3])+'</p><p>'+escape(body[-1])+'</p></body></html>'
msg.add_alternative(html,subtype='html')
msg.add_attachment(report.read_bytes(),maintype='text',subtype='csv',filename=report.name)
receipt=f/'delivery.json'
if receipt.exists():
 prior=json.loads(receipt.read_text());assert prior['report_sha256']==sha256(report.read_bytes()).hexdigest()
 print('already sent',prior['message_id']);raise SystemExit(0)
deliver_message(msg)
rec=dict(recipient=recipient,message_id=msg['Message-ID'],accepted_utc=datetime.now(timezone.utc).isoformat(),signals=len(lines),companies=len(unique),sessions=len(sessions),shortlisted_checks=900,report_sha256=sha256(report.read_bytes()).hexdigest())
receipt.write_text(json.dumps(rec,indent=2))
print(json.dumps(rec),flush=True)

