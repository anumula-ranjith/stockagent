"use client";


import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo, useRef, useState, type FormEvent } from "react";
import Link from "next/link";
import { Info, LoaderCircle, PanelLeftClose, PanelLeftOpen, X } from "lucide-react";
import type { ColumnDef } from "@tanstack/react-table";
import { useSession } from "@/components/providers";
import { SignInNotice, State } from "@/components/presentation";
import { StockIdentity } from "@/components/stock-identity";
import { DataTable } from "@/components/data-table";
import { Button } from "@/components/ui/button";
import { api, ApiError } from "@/lib/api";
import { ResultActions } from "./result-actions";
import { CrossoverBacktest } from "./crossover-backtest";
import { histogramStrategyNames, signalLabel as label, newStrategy, strategyBody, strategyDraft, type Strategy, type StrategyBatch, type StrategyDraft, type StrategyHistory, type StrategyResult, type SignalRow, type Direction } from "@/lib/strategy-types";
import s from "../screener/screener.module.css";
import c from "./strategies.module.css";

const num = (n:number|null) => n == null ? "—" : n.toLocaleString("en-IN",{maximumFractionDigits:2});

const columns:ColumnDef<SignalRow>[] = [
  {accessorKey:"ticker",header:"Company",cell:({row})=><div><StockIdentity ticker={row.original.ticker}/><small className={c.company}>{row.original.company_name}</small></div>},
  {accessorKey:"signal",header:"Signal",cell:({row})=><span className={row.original.signal.endsWith('sell')?c.sell:row.original.signal==='extreme_buy'?c.extreme:c.buy}>{label(row.original.signal)}</span>},
  {id:"ema",header:"EMA crossover",cell:({row})=><span>{row.original.ema_crossover_date??"—"}<small className={c.company}>{(row.original.ema_sell??row.original.ema_buy)?"In signal window":"Outside signal window"}</small></span>},
  {id:"macd",header:"MACD crossover",cell:({row})=><span>{row.original.macd_crossover_date??"—"}<small className={c.company}>{(row.original.macd_sell??row.original.macd_buy)?"In signal window":"Outside signal window"}</small></span>},
  {accessorKey:"close",header:"Close · ₹",cell:({row})=>num(row.original.close)},
  {id:"ema_values",header:"EMA fast / slow",cell:({row:r})=>`${num(r.original.ema_fast)} / ${num(r.original.ema_slow)}`},
  {id:"macd_values",header:"MACD / signal",cell:({row:r})=>`${num(r.original.macd)} / ${num(r.original.macd_signal)}`},
  {accessorKey:"industry",header:"Industry"},
  {id:"portfolio",header:"Review",cell:({row})=><Link href={`/portfolio?ticker=${encodeURIComponent(row.original.ticker)}`}>Open portfolio</Link>},
];
function StrategyInfo({draft, indexName}:{draft:StrategyDraft; indexName:string}) {
  const {screen, ema_lookback, macd_lookback, combined_lookback} = draft;
  const side=label(draft.direction);
  const position=draft.direction==="sell"?"below":"above";
  const paired = draft.signal_mode === "both_with_today";
  return <>
    <button type="button" className="icon-button" popoverTarget="strategy-info"
      aria-label="About this strategy" title="About this strategy"><Info size={18}/></button>
    <section id="strategy-info" popover="auto" aria-labelledby="strategy-info-title" className={c.info}>
      <header><h2 id="strategy-info-title">{draft.name.trim() || "Crossover strategy"}</h2>
        <button type="button" className="icon-button" aria-label="Close strategy explanation"
          popoverTarget="strategy-info" popoverTargetAction="hide"><X size={18}/></button></header>
      <p>The current settings check stocks in {indexName} for crossovers.</p>
      <ul>
        <li>EMA {screen.ema_fast} crosses {position} EMA {screen.ema_slow} within the latest {ema_lookback || "…"} trading sessions.</li>
        <li>MACD ({screen.macd_fast}, {screen.macd_slow}) crosses {position} its {screen.macd_signal}-session signal line within the latest {macd_lookback || "…"} trading sessions.</li>
      </ul>
      <p>{paired
        ? `Extreme ${side} requires both crossovers in their respective windows, with at least one on the latest price session.`
        : `Either crossover in its window gives a ${side}. When both cross within the latest ${combined_lookback || "…"} trading sessions, the signal is Extreme ${side}.`}
        {" "}{draft.require_above && (paired
          ? `Both indicators must still be ${position} their comparison lines.`
          : `Each qualifying indicator must still be ${position} its comparison line.`)}</p>
      <p>All windows include the latest price session. Your universe and screener filters also apply.</p>
    </section>
  </>;
}

export function Strategies({backtest=false}:{backtest?:boolean}) {
  const session=useSession();
  if(session.isPending)return <State>Checking your account…</State>;
  if(session.error)return <State error>{session.error.message}</State>;
  if(!session.data)return <SignInNotice next={backtest?"/strategies/backtest":"/strategies"}>Sign in to view strategies and backtests.</SignInNotice>;
  return <>
    <nav aria-label="Strategy views" className="flex flex-wrap gap-2 mb-4">
      <Button asChild variant={backtest?"secondary":"primary"}><Link aria-current={!backtest?"page":undefined} href="/strategies">Signals</Link></Button>
      <Button asChild variant={backtest?"primary":"secondary"}><Link aria-current={backtest?"page":undefined} href="/strategies/backtest">Crossover backtest</Link></Button>
    </nav>
    {backtest?<CrossoverBacktest user={session.data.id}/>:<StrategyWorkspace key={session.data.id} user={session.data.id}/>}
  </>;
}

type PastCrossover=Pick<SignalRow,"ticker"|"company_name"|"signal"|"ema_crossover_date"|"macd_crossover_date"> & {asof:string};

type ScanRange={from_date:string;to_date:string};

function useSignalSelection() {
  const [keys,setKeys]=useState<Set<string>>(()=>new Set());
  function toggle(items:string[],checked:boolean) {
    setKeys(previous=>{
      const next=new Set(previous);
      for(const item of items){if(checked)next.add(item);else next.delete(item);}
      return next;
    });
  }
  return {keys,toggle,clear:()=>setKeys(new Set())};
}

function SelectAll({label,checked,mixed,disabled,onChange}:{
  label:string;checked:boolean;mixed:boolean;disabled:boolean;onChange:(checked:boolean)=>void;
}) {
  return <label className={c.selectAll}><input type="checkbox" checked={checked} disabled={disabled}
    ref={input=>{if(input)input.indeterminate=mixed;}} onChange={event=>onChange(event.target.checked)}/>{label}</label>;
}

const historyKey=(row:PastCrossover)=>`${row.asof}/${row.ticker}`;

function CrossoverHistory({user,strategy,range,clearRange,recipient,busy}:{user:string;strategy:Strategy;range:ScanRange|null;clearRange:()=>void;recipient:string;busy:boolean}) {
  const selection=useSignalSelection();
  const [visiblePages,setVisiblePages]=useState(1);
  const [selecting,setSelecting]=useState(false);
  const [selectionError,setSelectionError]=useState("");
  const history=useInfiniteQuery({
    queryKey:["strategy-crossovers",user,strategy.id,strategy.revision,range],
    initialPageParam:null as string|null,
    queryFn:({pageParam,signal})=>{
      const params=new URLSearchParams(range??{});
      if(pageParam)params.set("before",pageParam);
      return api<{rows:PastCrossover[];before:string|null}>(`/strategies/${strategy.id}/crossovers?${params}`,{signal});
    },
    getNextPageParam:last=>last.before,
  });
  const pages=history.data?.pages??[];
  const allRows=pages.flatMap(page=>page.rows);
  const rows=pages.slice(0,visiblePages).flatMap(page=>page.rows);
  const picked=allRows.filter(row=>selection.keys.has(historyKey(row)));
  const allChecked=picked.length>0&&!history.hasNextPage&&picked.length===allRows.length;
  async function selectHistory(checked:boolean) {
    setSelectionError("");
    if(!checked){selection.clear();return;}
    setSelecting(true);
    try {
      let data=history.data;
      while(data?.pages.at(-1)?.before){
        const next=await history.fetchNextPage({cancelRefetch:false,throwOnError:true});
        if(!next.data||next.data.pages.length<=data.pages.length)throw new Error("Could not load every session. Try selecting all again.");
        data=next.data;
      }
      selection.toggle(data?.pages.flatMap(page=>page.rows.map(historyKey))??[],true);
    } catch(error){setSelectionError(error instanceof Error?error.message:"Could not select every session.");}
    finally{setSelecting(false);}
  }
  async function showOlder() {
    if(visiblePages>=pages.length){
      const next=await history.fetchNextPage();
      if(next.isError)return;
    }
    setVisiblePages(count=>count+1);
  }
  return <details className={`surface ${c.fold}`} open={strategy.matches === 0 || Boolean(range)}><summary id="past-crossovers">Historical crossovers</summary>
    <div className={s.resultHead}><div>
      <p>{strategy.name} · {range?`${range.from_date} through ${range.to_date}`:"All saved sessions"} · current rules</p></div>
      <div className={s.resultTools}>{range&&<Button variant="ghost" onClick={clearRange}>Show all dates</Button>}
        <span aria-live="polite">{selecting?"Selecting all matches…":`${picked.length} selected`}</span>
        {picked.length>0&&<Button variant="ghost" disabled={selecting} onClick={selection.clear}>Clear selection</Button>}
        <ResultActions user={user} disabled={!strategy.can_edit||busy||selecting} selection={{strategyId:strategy.id,revision:strategy.revision,rows:picked.map(({asof,ticker})=>({asof,ticker}))}} defaultRecipient={recipient}/>
      </div></div>
    {history.isError&&<State error>{history.error.message}</State>}
    {selectionError&&<State error>{selectionError}</State>}
    {history.isPending?<State>Loading historical crossovers…</State>:rows.length?
      <div className={c.shortlistScroll} role="region" aria-label="Historical crossover list" tabIndex={0}>
        <table aria-labelledby="past-crossovers"><thead><tr><th scope="col"><SelectAll label={range?"Select all in date range":"Select all dates"} checked={allChecked}
          mixed={!allChecked&&picked.length>0} disabled={busy||selecting||history.isFetching} onChange={selectHistory}/></th>{["Session","Company","Signal","EMA crossover","MACD crossover"].map(h=><th key={h} scope="col">{h}</th>)}</tr></thead>
          <tbody>{rows.map(r=><tr key={historyKey(r)}><td><input type="checkbox" aria-label={`Select ${r.ticker} on ${r.asof}`}
            disabled={busy||selecting} checked={selection.keys.has(historyKey(r))} onChange={e=>selection.toggle([historyKey(r)],e.target.checked)}/></td><td>{r.asof}</td><td><Link href={`/stocks/${encodeURIComponent(r.ticker)}`}>{r.ticker}</Link><small className={c.company}>{r.company_name}</small></td>
            <td>{label(r.signal)}</td><td>{r.ema_crossover_date??"—"}</td><td>{r.macd_crossover_date??"—"}</td></tr>)}</tbody></table>
      </div>:!history.isError&&<State>No qualifying companies in the saved sessions for these rules.</State>}
    {(history.hasNextPage||visiblePages<pages.length)&&<Button variant="ghost" disabled={selecting||history.isFetching} onClick={showOlder}>Load older matches</Button>}
  </details>;
}

function SignalResults({user,busy,selected,batchRevision,displayed,source,recipient}:{
  user:string;busy:boolean;selected:string;batchRevision:string|null;displayed:StrategyResult|null|undefined;source:string;recipient:string;
}) {
  const [search,setSearch]=useState("");
  const [signal,setSignal]=useState("all");
  const selection=useSignalSelection();
  const direction=displayed?.direction??"buy";
  const histogram=displayed?.signal_mode==="histogram_turn";
  const rsiCrossover=displayed?.signal_mode==="rsi_crossover";
  const resultColumns:ColumnDef<SignalRow>[]=rsiCrossover?[
    ...columns.slice(0,2),
    {id:"rsiAverage",header:"RSI SMA (14)",cell:({row})=>row.original.rsi_average?.toFixed(2)??"—"},
    {id:"previousRsi",header:"Previous RSI",cell:({row})=>row.original.previous_rsi?.toFixed(2)??"—"},
    {id:"rsi",header:"Latest RSI",cell:({row})=>row.original.rsi?.toFixed(2)??"—"},
  ]:histogram?[
    ...columns.slice(0,2),
    {id:"histogramPrevious",header:"Previous histogram",cell:({row})=>row.original.histogram_previous?.toFixed(4)??"—"},
    {id:"histogram",header:"Latest histogram",cell:({row})=>row.original.histogram?.toFixed(4)??"—"},
  ]:displayed?.min_histogram_pct!=null?[
    ...columns.slice(0,2),
    {accessorKey:"histogram_pct",header:"MACD histogram · % of close",cell:({row})=>row.original.histogram_pct==null?"—":`${row.original.histogram_pct.toFixed(3)}%`},
    ...columns.slice(2),
  ]:columns;
  const selectable=!!(selected&&batchRevision&&displayed?.asof);
  const rows=useMemo(()=>(displayed?.rows??[]).filter(row=>
    (signal==="all"||row.signal===signal)&&`${row.ticker} ${row.company_name??""}`.toLowerCase().includes(search.toLowerCase().trim())
  ),[displayed,signal,search]);
  const picked=(displayed?.rows??[]).filter(row=>selection.keys.has(row.ticker));
  const visibleCount=rows.filter(row=>selection.keys.has(row.ticker)).length;
  const allChecked=rows.length>0&&visibleCount===rows.length;
  const hiddenCount=picked.length-visibleCount;
  return <div className="surface">
          <div className={s.resultHead}><div><h2>{rsiCrossover?"RSI crossover signals":histogram?"MACD histogram signals":"Crossover signals"}</h2><p>{source||(displayed?"Default settings preview · not saved · preview again after editing":"Preview or save your settings to see matching companies.")}</p></div>
            <div className={s.resultTools}>{displayed?.min_histogram_pct!=null&&<span>Histogram {direction==="sell" ? `≤ −${displayed.min_histogram_pct}` : `≥ ${displayed.min_histogram_pct}`}% of close</span>}<label className="field">Find company<input type="search" value={search} onChange={e=>setSearch(e.target.value)} placeholder="Name or ticker"/></label><label className="field">Signal<select value={signal} onChange={e=>setSignal(e.target.value)}><option value="all">All signals</option><option value={direction}>{label(direction)}</option>{!histogram&&!rsiCrossover&&<option value={`extreme_${direction}`}>Extreme {label(direction)}</option>}</select></label>
              {selectable&&<><span aria-live="polite">{picked.length} selected{hiddenCount>0?` (${hiddenCount} outside filter)`:""}</span>
              {picked.length>0&&<Button variant="ghost" onClick={selection.clear}>Clear selection</Button>}</>}
              <ResultActions user={user} disabled={busy} defaultRecipient={recipient}
                selection={selected&&batchRevision&&displayed?.asof?{strategyId:selected,revision:batchRevision,rows:picked.map(row=>({ticker:row.ticker,asof:displayed.asof!}))}:null}/>
            </div>
          </div>
          {displayed?<DataTable scrollClassName={c.shortlistScroll} columns={resultColumns} data={rows} selection={selectable?{
            header:<SelectAll label="Select all matches" checked={allChecked} mixed={visibleCount>0&&!allChecked} disabled={busy} onChange={checked=>selection.toggle(rows.map(row=>row.ticker),checked)}/>,
            cell:row=><input type="checkbox" aria-label={`Select ${row.ticker}`} disabled={busy} checked={selection.keys.has(row.ticker)}
              onChange={event=>selection.toggle([row.ticker],event.target.checked)}/>,
          }:undefined} label={rsiCrossover?"RSI crossover signals":histogram?"MACD histogram signals":"Strategy crossover signals"} empty={rsiCrossover?"No stocks crossed their RSI signal line in this direction this session.":histogram?"No companies match the histogram rule for this session.":"No companies match the crossover windows and filters."}/>:<State>Save a strategy to retain daily signals, or preview the form inputs.</State>}
        </div>;
}

type SavedRecipients = {recipients:string[]; email_enabled:boolean};

function DailyAlertEditor({initial, busy, save}:{initial:string[]; busy:boolean; save:(addresses:string[])=>Promise<SavedRecipients>}) {
  const [addresses,setAddresses]=useState(initial.join(", "));
  const [feedback,setFeedback]=useState("");
  async function submit(event:FormEvent) {
    event.preventDefault();
    setFeedback("");
    try {
      const saved=await save(addresses.split(",").map(address=>address.trim()).filter(Boolean));
      setAddresses(saved.recipients.join(", "));
      setFeedback(saved.email_enabled ? "Daily recipients saved." : "Daily email alerts turned off.");
    } catch (error) {
      setFeedback(error instanceof Error ? error.message : "Could not save daily recipients.");
    }
  }
  return <details className={c.dailyAlerts}>
    <summary>Daily alert recipients</summary>
    <form onSubmit={submit}>
      <label className="field">Email addresses
        <input type="email" multiple value={addresses} disabled={busy} aria-describedby="daily-alert-help"
          onChange={event=>{setAddresses(event.target.value);setFeedback("");}}/>
      </label>
      <Button type="submit" variant="secondary" disabled={busy}>Save recipients</Button>
      <p id="daily-alert-help">Separate addresses with commas. Each recipient gets an email when a company joins the list compared with the previous trading session. Clear the field and save to turn off daily emails.</p>
      {feedback&&<p role="status">{feedback}</p>}
    </form>
  </details>;
}

function StrategyWorkspace({user}:{user:string}) {
  const client=useQueryClient();
  const [rsiSelected,setRsiSelected]=useState<"buy"|"sell"|null>(null);
  const [selection,setSelected]=useState<string|null>(null);
  const [settingsOpen,setSettingsOpen]=useState(false);
  const settingsForm=useRef<HTMLFormElement>(null);
  const [scanDate,setScanDate]=useState("");
  const [toDate,setToDate]=useState("");
  const [historyRange,setHistoryRange]=useState<ScanRange|null>(null);
  const [rangeErrors,setRangeErrors]=useState<string[]>([]);
  const [editedDraft,setDraft]=useState<StrategyDraft|null>(null);
  const [result,setResult]=useState<StrategyResult|null>(null);
  const [batchRevision,setBatchRevision]=useState<string|null>(null);
  const [source,setSource]=useState("");
  const [message,setMessage]=useState("");
  const strategies=useQuery({queryKey:["strategies",user],queryFn:({signal})=>api<{strategies:Strategy[];email_recipient:string;email_ready:boolean}>("/strategies",{signal})});
  const defaultBuy=strategies.data?.strategies.find(row=>row.name==="Crossover Buy Signal");
  const selected=rsiSelected?"":selection??defaultBuy?.id??"";
  const savedStrategy=strategies.data?.strategies.find(row=>row.id===selected);
  const histogramSide = savedStrategy?.name === histogramStrategyNames.buy ? "buy"
    : savedStrategy?.name === histogramStrategyNames.sell ? "sell" : null;
  const crossoverStrategies = strategies.data?.strategies.filter(row=>
    !row.is_custom&&row.name!==histogramStrategyNames.buy&&row.name!==histogramStrategyNames.sell)??[];
  const draft=editedDraft??(savedStrategy?strategyDraft(savedStrategy):newStrategy());
  const options=useQuery({queryKey:["strategy-options",user],queryFn:({signal})=>api<StrategyResult>("/strategies/preview",{method:"POST",signal,body:JSON.stringify(strategyBody(newStrategy()).config)})});
  const history=useQuery({queryKey:["strategy-history",user,selected],enabled:!!selected,
    queryFn:({signal})=>api<StrategyHistory[]>(`/strategies/${selected}/history`,{signal})});
  const latestScan=useQuery({
    queryKey:["strategy-latest",user,selected,savedStrategy?.revision,rsiSelected],
    enabled:!!(savedStrategy||rsiSelected) && result===null,
    queryFn:({signal})=>api<StrategyResult>("/strategies/preview",{
      method:"POST", signal, body:JSON.stringify(rsiSelected?{
        ...strategyBody(newStrategy()).config, signal_mode:"rsi_crossover", direction:rsiSelected,
      }:savedStrategy!.config),
    }),
    refetchInterval:60_000,
  });
  const sharedReadOnly=savedStrategy?.can_edit===false;
  const matchesSavedConfig=!!savedStrategy && JSON.stringify(strategyBody(strategyDraft(savedStrategy)).config)===JSON.stringify(strategyBody(draft).config);
  function refresh(){void client.invalidateQueries({queryKey:["strategies",user]});void client.invalidateQueries({queryKey:["strategy-history",user]});void client.invalidateQueries({queryKey:["strategy-crossovers",user]});void client.invalidateQueries({queryKey:["strategy-candidates",user]});}
  const busyError = (err:Error) => setMessage(err.message);
  const rangeRun=useMutation({mutationFn:async(range:ScanRange)=>{
    if(!savedStrategy||!matchesSavedConfig)throw new Error("Save the strategy settings before running a date range.");
    const base=`/strategies/${savedStrategy.id}`;
    const plan=await api<{revision:string;saved:number;pending:string[]}>(`${base}/sessions?${new URLSearchParams(range)}`);
    if(plan.revision!==savedStrategy.revision)throw new Error("The saved settings changed. Reselect the strategy and run again.");
    setHistoryRange(range);
    const total=plan.saved+plan.pending.length;
    let completed=plan.saved;
    const failed:string[]=[];
    for(const day of plan.pending){
      setMessage(`Scanning ${day} · ${completed} of ${total} sessions saved. Keep this page open.`);
      try {
        const batch=await api<StrategyBatch>(`${base}/run?asof=${day}&revision=${plan.revision}`,{method:"POST"});
        if(batch.asof!==day)throw new Error(`Expected the saved scan for ${day}.`);
        completed++;
      } catch(error) {
        if(!(error instanceof ApiError) || ![404,503].includes(error.status))throw error;
        failed.push(`${day} · ${error.message}`);
        setRangeErrors([...failed]);
      }
    }
    return total?`${completed} of ${total} trading sessions saved for ${range.from_date} through ${range.to_date}. ${failed.length?failed.length+" unavailable. ":""}See Historical crossovers below.`:"No stored trading sessions in this date range.";
  },onMutate:()=>{setRangeErrors([]);setMessage("Finding trading sessions…");},
    onSuccess:setMessage,onError:busyError,onSettled:refresh});
  const preview=useMutation({mutationFn:async(day:string|null)=>{
    const path=day?`/strategies/preview?asof=${encodeURIComponent(day)}`:"/strategies/preview";
    const result=await api<StrategyResult>(path,{method:"POST",body:JSON.stringify(strategyBody(draft).config)});
    if(day && result.asof!==day)throw new Error(`The server did not return the requested session for ${day}.`);
    return result;
  },onSuccess:(r,day)=>{setResult(r);setBatchRevision(null);setSource(day?`Historical scan · ${day} · current form inputs`:"Preview · current form inputs · not saved");setMessage("");},onError:busyError});
  const save=useMutation({mutationFn:async()=>{
    const saved=await api<Strategy>(selected?`/strategies/${selected}`:"/strategies",{method:selected?"PUT":"POST",body:JSON.stringify(strategyBody(draft))});
    setSelected(saved.id);
    return api<StrategyBatch>(`/strategies/${saved.id}/run`,{method:"POST"});
  },onSuccess:b=>{setResult(b.result);setBatchRevision(b.revision);setSource("Saved scan · "+b.asof);setMessage(b.result.provisional?"Settings saved. Showing provisional signals.":"Strategy and recent session history saved. Portfolio candidates updated.");},onError:busyError,onSettled:refresh});
  const run=useMutation({mutationFn:async(day:string|null)=>{
    const batch=await api<StrategyBatch>(`/strategies/${selected}/run${day?"?asof="+day:""}`,{method:"POST"});
    if(day&&batch.asof!==day)throw new Error(`The server did not return the requested session for ${day}.`);
    return batch;
  },onSuccess:(b,day)=>{setResult(b.result);setBatchRevision(b.revision);setSource((day?"Saved historical scan · ":"Saved scan · ")+b.asof);setMessage(b.result.provisional?"Showing provisional signals using the saved strategy settings.":"Scan saved using the saved strategy settings.");refresh();},onError:busyError});
  const load=useMutation({mutationFn:(h:Pick<StrategyHistory,'asof'|'revision'>&{strategy_id?:string})=>api<StrategyBatch>(`/strategies/${h.strategy_id??selected}/history?asof=${h.asof}&revision=${h.revision}`),
    onSuccess:b=>{setResult(b.result);setBatchRevision(b.revision);setSource("Saved history · "+b.asof);setMessage("");},onError:busyError});
  const dailyRecipients=useMutation({
    mutationFn:(recipients:string[])=>api<SavedRecipients>(`/strategies/${selected}/daily-alert-recipients`,{method:"PUT",body:JSON.stringify({recipients})}),
    onSuccess:saved=>{
      setDraft(current=>({...current??draft,email_enabled:saved.email_enabled}));
      client.setQueryData<typeof strategies.data>(["strategies",user],data=>data&&({...data,strategies:data.strategies.map(row=>
        row.id===selected ? {...row,email_enabled:saved.email_enabled,daily_email_recipients:saved.recipients} : row)}));
    },
  });
  const createHistogram=useMutation({
    mutationFn:(direction:Direction)=>api<Strategy>(`/strategies/histogram-${direction}`,{method:"POST"}),
    onSuccess:saved=>{
      choose(saved.id);
      setDraft(strategyDraft(saved));
      setSettingsOpen(true);
      client.setQueryData<typeof strategies.data>(["strategies",user],data=>data&&({...data,
        strategies:[...data.strategies.filter(row=>row.id!==saved.id),saved]}));
      refresh();
    },onError:busyError,
  });
  const busy=rangeRun.isPending||preview.isPending||save.isPending||run.isPending||load.isPending||dailyRecipients.isPending||createHistogram.isPending;
  const set=(patch:Partial<StrategyDraft>)=>{setDraft(current=>({...current??draft,...patch}));setMessage("");};
  function choose(id:string){setRsiSelected(null);setHistoryRange(null);setRangeErrors([]);setSelected(id);const saved=strategies.data?.strategies.find(s=>s.id===id);setDraft(saved?strategyDraft(saved):newStrategy());setResult(null);setBatchRevision(null);setSource("");setMessage("");}
  const canChooseHistogram = (direction:Direction) => strategies.data?.strategies.some(row=>
    row.name===histogramStrategyNames[direction] || row.name===`Crossover ${label(direction)} Signal`);
  function chooseHistogram(direction:Direction){
    const existing=strategies.data?.strategies.find(row=>row.name===histogramStrategyNames[direction]);
    if(existing){choose(existing.id);setSettingsOpen(true);}
    else {setMessage("");createHistogram.mutate(direction);}
  }
  function submit(e:FormEvent){e.preventDefault();if(draft.screen.ema_fast>=draft.screen.ema_slow||draft.screen.macd_fast>=draft.screen.macd_slow){setMessage("Each fast period must be shorter than its slow period.");return;}save.mutate();}
  const recipient=savedStrategy?.email_recipient||strategies.data?.email_recipient||"";
  const displayed=result??latestScan.data??null;
  const period=(key:'ema_lookback'|'macd_lookback',title:string)=><label className="field">{title}<input required type="number" min={1} max={20} value={draft[key]} onChange={e=>set({[key]:e.target.valueAsNumber})}/></label>;
  return <>
    <section className={`surface ${c.savedStrategies}`} aria-labelledby="saved-strategies-heading">
      <div className={c.savedStrategiesHead}>
        <div><h2 id="saved-strategies-heading">Nifty 500 crossover strategies</h2>
          <p>Nifty 500 technical signals use candle history and Angel One quotes. The latest scan checks for updates every minute during trading.</p></div>
        {selected && <StrategyInfo draft={draft} indexName="Nifty 500"/>}
      </div>
      {sharedReadOnly && <p className={c.emptyStrategies}>Shared strategy · view saved signals or preview a date.</p>}
      {strategies.data?.strategies.length ? <div className={c.savedStrategyLinks} aria-label="Choose a saved strategy">
        {crossoverStrategies.map(row=><Button key={row.id} type="button" variant={selected===row.id?"primary":"secondary"}
          aria-pressed={selected===row.id} disabled={busy} onClick={()=>choose(row.id)}>
          {row.name}{row.enabled?'':' · paused'}
        </Button>)}
        {(canChooseHistogram("buy")||canChooseHistogram("sell"))&&<Button type="button"
          variant={histogramSide?"primary":"secondary"} aria-pressed={!!histogramSide} disabled={busy}
          onClick={()=>chooseHistogram(histogramSide??(canChooseHistogram("buy")?"buy":"sell"))}>
          {createHistogram.isPending?"Creating…":"Crossover Buy/Sell + Histogram"}</Button>}
      </div> : !strategies.isPending && !strategies.isError ? <p className={c.emptyStrategies}>No saved Nifty 500 crossover strategies are available.</p> : null}
      {histogramSide&&<div className={c.savedStrategyLinks}><label className="field">Histogram strategy direction
        <select value={histogramSide} disabled={busy} onChange={event=>chooseHistogram(event.target.value as Direction)}>
          <option value="buy" disabled={!canChooseHistogram("buy")}>Buy</option>
          <option value="sell" disabled={!canChooseHistogram("sell")}>Sell</option>
        </select></label></div>}
      <div className={c.savedStrategyLinks}>{(["buy","sell"] as const).map(side=><Button key={side} type="button" disabled={busy}
        variant={rsiSelected===side?"primary":"secondary"} aria-pressed={rsiSelected===side}
        onClick={()=>{choose("");setRsiSelected(side);setSettingsOpen(false);}}>RSI Crossover {label(side)}</Button>)}</div>
      {rsiSelected&&<p className={c.emptyStrategies}>Stocks whose RSI (14) crossed {rsiSelected==="buy"?"above":"below"} its 14-session simple moving average on the scan date.</p>}
    </section>
    {!!strategies.data?.strategies.some(row=>row.is_custom) &&
      <section className={`surface ${c.savedStrategies}`}><h2>Custom screener strategies</h2>
        <div className={c.savedStrategyLinks}>{strategies.data.strategies.filter(row=>row.is_custom).map(row=>
          <Link key={row.id} href={`/strategies/builder?strategy=${row.id}`}>{row.name}</Link>)}</div>
      </section>}
    <details hidden className={`surface ${c.fold}`}><summary>Strategy and scan dates</summary><div className={c.top}>
      <div className={c.toolbarHead}>
      <form className={c.dateScan} onSubmit={e=>{
        e.preventDefault();
        if(!settingsForm.current?.checkValidity()){setSettingsOpen(true);setMessage("Check the strategy settings before running the historical scan.");return;}
        if(toDate){rangeRun.mutate({from_date:scanDate,to_date:toDate});return;}
        setHistoryRange(null);setRangeErrors([]);
        if(matchesSavedConfig&&!sharedReadOnly)run.mutate(scanDate);else preview.mutate(scanDate);
      }}>
        <label className="field">From date<input type="date" required value={scanDate}
          max={toDate||options.data?.asof||undefined} disabled={busy} onChange={e=>setScanDate(e.target.value)}/></label>
        <label className="field">To date<input type="date" value={toDate} min={scanDate||undefined}
          max={options.data?.asof??undefined} disabled={busy} onChange={e=>setToDate(e.target.value)}/></label>
        <Button type="submit" variant="secondary" disabled={busy||!scanDate||(sharedReadOnly&&!!toDate)}>{toDate?"Run date range":"Run for date"}</Button>
      </form>
      </div>
      {savedStrategy&&!sharedReadOnly&&<DailyAlertEditor key={savedStrategy.id} busy={busy} save={dailyRecipients.mutateAsync}
        initial={savedStrategy.daily_email_recipients??(savedStrategy.email_enabled&&recipient?[recipient]:[])}/>}
    </div>
    </details>
    {strategies.isError&&<State error>{strategies.error.message}</State>}
    {options.isError&&<State error>{options.error.message}</State>}
    <div className={s.layout}>
      <div className={c.sidebarTools}>
        <Button type="button" variant="secondary" aria-controls="strategy-settings" aria-expanded={settingsOpen}
          disabled={!selected} onClick={()=>setSettingsOpen(open=>!open)}>
          {settingsOpen?<PanelLeftClose size={16}/>:<PanelLeftOpen size={16}/>}
          {settingsOpen?"Collapse settings":"Expand settings"}
        </Button>
      </div>
      <form id="strategy-settings" ref={settingsForm} hidden={!settingsOpen} onSubmit={submit} className={s.filter}>
        <h2>Strategy settings</h2>
        <fieldset><legend>Crossover windows</legend>
          <label className="field">Signal rule<select value={draft.signal_mode} onChange={e=>set({signal_mode:e.target.value as StrategyDraft['signal_mode']})}><option value="either">Either crossover; combine for Extreme {label(draft.direction)}</option><option value="both_with_today">Both crossovers, at least one this session</option></select></label>
          {period('ema_lookback',`EMA ${label(draft.direction)} · recent sessions`)}{period('macd_lookback',`MACD ${label(draft.direction)} · recent sessions`)}
          {histogramSide&&<label className="field">Minimum MACD histogram (% of close)
            <input type="number" required min={0.001} max={100} step="any"
              value={draft.min_histogram_pct!=null&&Number.isFinite(draft.min_histogram_pct)?draft.min_histogram_pct:""}
              onChange={event=>set({min_histogram_pct:event.target.valueAsNumber})}/>
            <small>The latest {histogramSide==="sell"?"negative":"positive"} MACD histogram must reach this size as a percentage of the closing price.</small>
          </label>}
          <label className={c.check}><input type="checkbox" checked={draft.require_above} onChange={e=>set({require_above:e.target.checked})}/>Require indicators to remain {draft.direction==="sell"?"below":"above"} today</label>
        </fieldset>
        <div className={c.actions}><Button type="submit" disabled={!selected||busy||sharedReadOnly}>{save.isPending?"Saving…":"Save strategy and scan"}</Button><Button type="button" variant="secondary" disabled={busy} onClick={e=>{if(e.currentTarget.form?.reportValidity())preview.mutate(null);}}>Preview</Button></div>
      </form>
      <section className={`${s.results} ${settingsOpen?"":c.fullWidth}`} aria-label="Strategy results" aria-busy={busy}>
        {message&&<p className={c.message} role="status">{message}</p>}
        {!result && (selected||rsiSelected) && latestScan.isFetching && <p role="status" className={c.scanStatus}>
          <LoaderCircle className={c.scanSpinner} size={16} aria-hidden="true"/>
          Checking the latest price session…
        </p>}
        {!result && latestScan.isError && <State error>{latestScan.error.message}</State>}
        {busy&&<p role="status">{save.isPending?"Saving strategy and recent history…":"Working…"}</p>}
        {displayed?.quote_warning && <p role="status">{displayed.quote_warning}</p>}
        <SignalResults key={JSON.stringify([selected,batchRevision,displayed?.asof])}
          user={user} busy={busy} selected={selected} batchRevision={sharedReadOnly?null:batchRevision} displayed={displayed} source={displayed?.provisional ? `Angel One · ${displayed.captured_at ? new Date(displayed.captured_at).toLocaleString("en-IN",{timeZone:"Asia/Kolkata"})+" IST" : displayed.asof} · provisional signals` : source || (latestScan.data ? `Latest price session · ${latestScan.data.asof}` : "")} recipient={recipient}/>

        {rangeErrors.length>0&&<details><summary>Unavailable sessions ({rangeErrors.length})</summary><ul>{rangeErrors.map(error=><li key={error}>{error}</li>)}</ul></details>}
        {savedStrategy&&<CrossoverHistory key={JSON.stringify([savedStrategy.id,savedStrategy.revision,historyRange])} busy={busy} user={user} strategy={savedStrategy} range={historyRange} clearRange={()=>setHistoryRange(null)} recipient={recipient}/>}
        <details className={`surface ${c.fold}`}><summary>Saved session history</summary><div className={s.resultHead}><div><p>Recent sessions are retained for later review. Each rule version has its own history.</p></div></div>
          {history.isError?<State error>{history.error.message}</State>:!selected?<State>Select or save a strategy to see its history.</State>:!history.data?.length?<State>No saved scans yet. Run the strategy to capture recent sessions.</State>:<div className="table-scroll"><table><thead><tr><th>Session</th><th>Matches</th><th>Rule version</th>{!sharedReadOnly&&<th>Email</th>}<th>View</th></tr></thead><tbody>{history.data.map(h=><tr key={h.asof+h.revision}><td>{h.asof}</td><td>{h.matches}</td><td><span title={h.revision}>{h.revision.slice(0,8)}</span></td>{!sharedReadOnly&&<td>{h.email_error?<span title={h.email_error}>Failed · retry available</span>:h.emailed_at?'Sent':'Not sent'}</td>}<td><Button variant="ghost" disabled={busy} onClick={()=>load.mutate(h)}>View scan</Button></td></tr>)}</tbody></table></div>}
        </details>
        <details className={`surface ${c.fold}`}><summary>Scan summary</summary>
          <div className={s.stats}><div><span>Price session</span><strong>{displayed?.asof??"—"}</strong></div><div><span>{label(displayed?.direction??draft.direction)} signals</span><strong>{displayed?.rows.filter(r=>r.signal===(displayed?.direction??draft.direction)).length??0}</strong></div><div><span>Extreme {label(displayed?.direction??draft.direction)} signals</span><strong>{displayed?.rows.filter(r=>r.signal===`extreme_${displayed?.direction??draft.direction}`).length??0}</strong></div></div>
        <p className={s.note}>Latest signals include the validated provisional candle when available. Saved session history uses completed prices. Missing history never counts as an observed crossover. Signals are strategy labels for research.</p>
        </details>
      </section>
    </div>
  </>;
}
