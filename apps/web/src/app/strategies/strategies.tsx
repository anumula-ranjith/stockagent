"use client";

import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo, useRef, useState, type FormEvent } from "react";
import Link from "next/link";
import { ChevronDown, Info, PanelLeftClose, PanelLeftOpen, X } from "lucide-react";
import type { ColumnDef } from "@tanstack/react-table";
import { useSession } from "@/components/providers";
import { SignInNotice, State } from "@/components/presentation";
import { UniverseFilters } from "@/components/universe-filters";
import { StockIdentity } from "@/components/stock-identity";
import { DataTable } from "@/components/data-table";
import { Button } from "@/components/ui/button";
import { api, ApiError } from "@/lib/api";
import { ResultActions } from "./result-actions";
import type { ScreenFilters } from "@/lib/screen-filters";
import { signalLabel as label, newStrategy, strategyBody, strategyDraft, type Strategy, type StrategyBatch, type StrategyDraft, type StrategyHistory, type StrategyResult, type SignalRow } from "@/lib/strategy-types";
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
const rankingColumns:ColumnDef<SignalRow>[]=[
  {accessorKey:"combined_rank",header:"Combined rank"},
  {accessorKey:"combined_score",header:"Combined score",cell:({row})=>num(row.original.combined_score??null)},
  {id:"today",header:"Crossed this session",cell:({row})=>row.original.crossed_today?.join(' + ')||'—'},
];

function StrategyInfo({draft, indexName}:{draft:StrategyDraft; indexName:string}) {
  const {screen, top_combined, ema_lookback, macd_lookback, combined_lookback} = draft;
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
      <p>{top_combined !== null && Number.isFinite(top_combined)
        ? `The current settings rank stocks in ${indexName} by Combined score and check the top ${top_combined} for crossovers.`
        : `The current settings check stocks in ${indexName} for crossovers.`}</p>
      <ul>
        <li>EMA {screen.ema_fast} crosses {position} EMA {screen.ema_slow} within the latest {ema_lookback || "…"} trading sessions.</li>
        <li>MACD ({screen.macd_fast}, {screen.macd_slow}) crosses {position} its {screen.macd_signal}-session signal line within the latest {macd_lookback || "…"} trading sessions.</li>
      </ul>
      <p>{paired
        ? `Extreme ${side} requires both crossovers in their respective windows, with at least one on the latest completed session.`
        : `Either crossover in its window gives a ${side}. When both cross within the latest ${combined_lookback || "…"} trading sessions, the signal is Extreme ${side}.`}
        {" "}{draft.require_above && (paired
          ? `Both indicators must still be ${position} their comparison lines.`
          : `Each qualifying indicator must still be ${position} its comparison line.`)}</p>
      <p>All windows include the latest completed session. Your universe and screener filters also apply.</p>
    </section>
  </>;
}

function RankedShortlist({result}:{result:StrategyResult}) {
  const [expanded,setExpanded]=useState(false);
  const stocks=result.ranked_universe ?? [];
  const matches=new Set(result.rows.map(row=>row.ticker));
  return <section className={`surface ${c.history}`} aria-labelledby="shortlist-heading">
    <div className={s.resultHead}>
      <div><h2 id="shortlist-heading">Top Combined-score shortlist</h2>
        <p>{stocks.length} selected from {result.ranking_available} scored stocks · {result.ranking_asof} · before crossover filters</p></div>
      <Button type="button" variant="ghost" aria-expanded={expanded} aria-controls="ranked-shortlist"
        onClick={()=>setExpanded(open=>!open)}>
        <ChevronDown size={16} className={expanded?c.chevronUp:undefined}/>{expanded?"Collapse shortlist":"Expand shortlist"}
      </Button>
    </div>
    <div id="ranked-shortlist" hidden={!expanded} className={c.shortlistScroll} role="region" aria-labelledby="shortlist-heading" tabIndex={0}>
      <table aria-labelledby="shortlist-heading">
        <thead><tr>{["Rank","Company","Combined score","Recent EMA cross","Recent MACD cross","Crossed this session","Result"].map(title=><th scope="col" key={title}>{title}</th>)}</tr></thead>
        <tbody>{stocks.map(stock=><tr key={stock.ticker}>
          <td>{stock.combined_rank}</td>
          <td><StockIdentity ticker={stock.ticker}/><small className={c.company}>{stock.company_name}</small></td>
          <td>{num(stock.combined_score)}</td><td>{stock.ema_crossover_date??"—"}</td><td>{stock.macd_crossover_date??"—"}</td>
          <td>{stock.crossed_today?.join(" + ")||"—"}</td><td>{matches.has(stock.ticker)?"Matched":"No signal"}</td>
        </tr>)}</tbody>
      </table>
    </div>
  </section>;
}

export function Strategies() {
  const session=useSession();
  if(session.isPending)return <State>Checking your account…</State>;
  if(session.error)return <State error>{session.error.message}</State>;
  if(!session.data)return <SignInNotice next="/strategies">Sign in to save strategies, signal history, and email preferences.</SignInNotice>;
  return <StrategyWorkspace key={session.data.id} user={session.data.id}/>;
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
        <ResultActions user={user} disabled={busy||selecting} selection={{strategyId:strategy.id,revision:strategy.revision,rows:picked.map(({asof,ticker})=>({asof,ticker}))}} defaultRecipient={recipient}/>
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
  const selectable=!!(selected&&batchRevision&&displayed?.asof);
  const rows=useMemo(()=>(displayed?.rows??[]).filter(row=>
    (signal==="all"||row.signal===signal)&&`${row.ticker} ${row.company_name??""}`.toLowerCase().includes(search.toLowerCase().trim())
  ),[displayed,signal,search]);
  const picked=(displayed?.rows??[]).filter(row=>selection.keys.has(row.ticker));
  const visibleCount=rows.filter(row=>selection.keys.has(row.ticker)).length;
  const allChecked=rows.length>0&&visibleCount===rows.length;
  const hiddenCount=picked.length-visibleCount;
  return <div className="surface">
          <div className={s.resultHead}><div><h2>Crossover signals</h2><p>{source||(displayed?"Default settings preview · not saved · preview again after editing":"Preview or save your settings to see matching companies.")}</p></div>
            <div className={s.resultTools}><label className="field">Find company<input type="search" value={search} onChange={e=>setSearch(e.target.value)} placeholder="Name or ticker"/></label><label className="field">Signal<select value={signal} onChange={e=>setSignal(e.target.value)}><option value="all">All signals</option><option value={direction}>{label(direction)}</option><option value={`extreme_${direction}`}>Extreme {label(direction)}</option></select></label>
              {selectable&&<><span aria-live="polite">{picked.length} selected{hiddenCount>0?` (${hiddenCount} outside filter)`:""}</span>
              {picked.length>0&&<Button variant="ghost" onClick={selection.clear}>Clear selection</Button>}</>}
              <ResultActions user={user} disabled={busy} defaultRecipient={recipient}
                selection={selected&&batchRevision&&displayed?.asof?{strategyId:selected,revision:batchRevision,rows:picked.map(row=>({ticker:row.ticker,asof:displayed.asof!}))}:null}/>
            </div>
          </div>
          {displayed?<DataTable scrollClassName={c.shortlistScroll} columns={displayed.ranked_universe?[...columns.slice(0,2),...rankingColumns,...columns.slice(2)]:columns} data={rows} selection={selectable?{
            header:<SelectAll label="Select all matches" checked={allChecked} mixed={visibleCount>0&&!allChecked} disabled={busy} onChange={checked=>selection.toggle(rows.map(row=>row.ticker),checked)}/>,
            cell:row=><input type="checkbox" aria-label={`Select ${row.ticker}`} disabled={busy} checked={selection.keys.has(row.ticker)}
              onChange={event=>selection.toggle([row.ticker],event.target.checked)}/>,
          }:undefined} label="Strategy crossover signals" empty="No companies match the crossover windows and filters."/>:<State>Save a strategy to retain daily signals, or preview the form inputs.</State>}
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
  const [selected,setSelected]=useState("");
  const [settingsOpen,setSettingsOpen]=useState(false);
  const settingsForm=useRef<HTMLFormElement>(null);
  const [scanDate,setScanDate]=useState("");
  const [toDate,setToDate]=useState("");
  const [historyRange,setHistoryRange]=useState<ScanRange|null>(null);
  const [rangeErrors,setRangeErrors]=useState<string[]>([]);
  const [draft,setDraft]=useState<StrategyDraft>(newStrategy);
  const [result,setResult]=useState<StrategyResult|null>(null);
  const [batchRevision,setBatchRevision]=useState<string|null>(null);
  const [source,setSource]=useState("");
  const [message,setMessage]=useState("");
  const strategies=useQuery({queryKey:["strategies",user],queryFn:({signal})=>api<{strategies:Strategy[];email_recipient:string;email_ready:boolean}>("/strategies",{signal})});
  const options=useQuery({queryKey:["strategy-options",user],queryFn:({signal})=>api<StrategyResult>("/strategies/preview",{method:"POST",signal,body:JSON.stringify(strategyBody(newStrategy()).config)})});
  const history=useQuery({queryKey:["strategy-history",user,selected],enabled:!!selected,
    queryFn:({signal})=>api<StrategyHistory[]>(`/strategies/${selected}/history`,{signal})});
  const savedStrategy=strategies.data?.strategies.find(row=>row.id===selected);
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
  },onSuccess:b=>{setResult(b.result);setBatchRevision(b.revision);setSource("Saved scan · "+b.asof);setMessage("Strategy and recent session history saved. Portfolio candidates updated.");},onError:busyError,onSettled:refresh});
  const run=useMutation({mutationFn:async(day:string|null)=>{
    const batch=await api<StrategyBatch>(`/strategies/${selected}/run${day?"?asof="+day:""}`,{method:"POST"});
    if(day&&batch.asof!==day)throw new Error(`The server did not return the requested session for ${day}.`);
    return batch;
  },onSuccess:(b,day)=>{setResult(b.result);setBatchRevision(b.revision);setSource((day?"Saved historical scan · ":"Saved scan · ")+b.asof);setMessage("Scan saved using the saved strategy settings.");refresh();},onError:busyError});
  const load=useMutation({mutationFn:(h:Pick<StrategyHistory,'asof'|'revision'>&{strategy_id?:string})=>api<StrategyBatch>(`/strategies/${h.strategy_id??selected}/history?asof=${h.asof}&revision=${h.revision}`),
    onSuccess:b=>{setResult(b.result);setBatchRevision(b.revision);setSource("Saved history · "+b.asof);setMessage("");},onError:busyError});
  const dailyRecipients=useMutation({
    mutationFn:(recipients:string[])=>api<SavedRecipients>(`/strategies/${selected}/daily-alert-recipients`,{method:"PUT",body:JSON.stringify({recipients})}),
    onSuccess:saved=>{
      setDraft(current=>({...current,email_enabled:saved.email_enabled}));
      client.setQueryData<typeof strategies.data>(["strategies",user],data=>data&&({...data,strategies:data.strategies.map(row=>
        row.id===selected ? {...row,email_enabled:saved.email_enabled,daily_email_recipients:saved.recipients} : row)}));
    },
  });
  const busy=rangeRun.isPending||preview.isPending||save.isPending||run.isPending||load.isPending||dailyRecipients.isPending;
  const set=(patch:Partial<StrategyDraft>)=>{setDraft(d=>({...d,...patch}));setMessage("");};
  const screenSet=(patch:Partial<ScreenFilters>)=>setDraft(d=>({...d,screen:{...d.screen,...patch}}));
  function choose(id:string){setHistoryRange(null);setRangeErrors([]);setSelected(id);const saved=strategies.data?.strategies.find(s=>s.id===id);setDraft(saved?strategyDraft(saved):newStrategy());setResult(null);setBatchRevision(null);setSource("");setMessage("");if(saved?.asof)load.mutate({asof:saved.asof,revision:saved.revision,strategy_id:id});}
  function submit(e:FormEvent){e.preventDefault();if(draft.screen.ema_fast>=draft.screen.ema_slow||draft.screen.macd_fast>=draft.screen.macd_slow){setMessage("Each fast period must be shorter than its slow period.");return;}save.mutate();}
  const recipient=savedStrategy?.email_recipient||strategies.data?.email_recipient||"";
  const data=result??options.data;
  const displayed=result??(!selected&&draft.direction==="buy"&&draft.signal_mode==="either"&&draft.top_combined===null?options.data:null);
  const period=(key:'ema_lookback'|'macd_lookback',title:string)=><label className="field">{title}<input required type="number" min={1} max={20} value={draft[key]} onChange={e=>set({[key]:e.target.valueAsNumber})}/></label>;
  return <>
    <section className={`surface ${c.savedStrategies}`} aria-labelledby="saved-strategies-heading">
      <div className={c.savedStrategiesHead}>
        <div><h2 id="saved-strategies-heading">Crossover strategies</h2>
          <p>{strategies.isPending ? "Loading your saved strategies…" : `${strategies.data?.strategies.length ?? 0} saved · choose one to view its signals and history`}</p></div>
        <div className={c.strategyPicker}>
          <label className="field">Saved strategy<select value={selected} disabled={busy || strategies.isPending} onChange={e=>choose(e.target.value)}>
            <option value="">New strategy</option>{strategies.data?.strategies.map(row=><option key={row.id} value={row.id}>{row.name}{row.enabled?'':' · paused'}</option>)}
          </select></label>
          <StrategyInfo draft={draft} indexName={data?.index_options?.[draft.screen.index_code]??draft.screen.index_code}/>
        </div>
      </div>
      {strategies.data?.strategies.length ? <div className={c.savedStrategyLinks} aria-label="Choose a saved strategy">
        {strategies.data.strategies.map(row=><Button key={row.id} type="button" variant={selected===row.id?"primary":"secondary"}
          aria-pressed={selected===row.id} disabled={busy} onClick={()=>choose(row.id)}>
          {row.name}{row.enabled?'':' · paused'}
        </Button>)}
      </div> : !strategies.isPending && !strategies.isError ? <p className={c.emptyStrategies}>No saved strategies yet. Open the scan settings below, configure a crossover, then save it.</p> : null}
    </section>
    <details className={`surface ${c.fold}`}><summary>Strategy and scan dates</summary><div className={c.top}>
      <div className={c.toolbarHead}>
      <form className={c.dateScan} onSubmit={e=>{
        e.preventDefault();
        if(!settingsForm.current?.checkValidity()){setSettingsOpen(true);setMessage("Check the strategy settings before running the historical scan.");return;}
        if(toDate){rangeRun.mutate({from_date:scanDate,to_date:toDate});return;}
        setHistoryRange(null);setRangeErrors([]);
        if(matchesSavedConfig)run.mutate(scanDate);else preview.mutate(scanDate);
      }}>
        <label className="field">From date<input type="date" required value={scanDate}
          max={toDate||options.data?.asof||undefined} disabled={busy} onChange={e=>setScanDate(e.target.value)}/></label>
        <label className="field">To date<input type="date" value={toDate} min={scanDate||undefined}
          max={options.data?.asof??undefined} disabled={busy} onChange={e=>setToDate(e.target.value)}/></label>
        <Button type="submit" variant="secondary" disabled={busy||!scanDate}>{toDate?"Run date range":"Run for date"}</Button>
      </form>
      </div>
      {savedStrategy&&<DailyAlertEditor key={savedStrategy.id} busy={busy} save={dailyRecipients.mutateAsync}
        initial={savedStrategy.daily_email_recipients??(savedStrategy.email_enabled&&recipient?[recipient]:[])}/>}
    </div>
    </details>
    {strategies.isError&&<State error>{strategies.error.message}</State>}
    {options.isError&&<State error>{options.error.message}</State>}
    <div className={s.layout}>
      {settingsOpen&&<UniverseFilters draft={draft.screen} set={screenSet} data={data}/>}
      <div className={c.sidebarTools}>
        <Button type="button" variant="secondary" aria-controls="strategy-settings" aria-expanded={settingsOpen}
          onClick={()=>setSettingsOpen(open=>!open)}>
          {settingsOpen?<PanelLeftClose size={16}/>:<PanelLeftOpen size={16}/>}
          {settingsOpen?"Collapse settings":"Expand settings"}
        </Button>
      </div>
      <form id="strategy-settings" ref={settingsForm} hidden={!settingsOpen} onSubmit={submit} className={s.filter}>
        <h2>Strategy settings</h2>
        <label className="field">Name<input required maxLength={80} value={draft.name} onChange={e=>set({name:e.target.value})}/></label>
        <label className="field">Crossover direction<select value={draft.direction} onChange={e=>{
          const direction=e.target.value==="sell"?"sell":"buy";
          set({direction,name:/^Crossover (Buy|Sell) Signal$/.test(draft.name)?`Crossover ${label(direction)} Signal`:draft.name});
          setResult(null);setBatchRevision(null);
        }}><option value="buy">Buy · crosses above</option><option value="sell">Sell · crosses below</option></select></label>
        <fieldset><legend>Combined-score shortlist</legend>
          <label className={c.check}><input type="checkbox" checked={draft.top_combined!==null} onChange={e=>set({top_combined:e.target.checked?30:null})}/>Screen only the top Combined scores</label>
          {draft.top_combined!==null&&<label className="field">Top stock count<input type="number" required min={1} max={500} value={Number.isFinite(draft.top_combined)?draft.top_combined:""} onChange={e=>set({top_combined:e.target.valueAsNumber})}/></label>}
          <p className={s.note}>Uses the ranker’s default Combined score within your selected index, cap, industry and F&amp;O universe. Selects the highest scores before applying crossover and other screener conditions. Ties use ticker order.</p>
        </fieldset>
        <fieldset><legend>Crossover windows</legend>
          <label className="field">Signal rule<select value={draft.signal_mode} onChange={e=>set({signal_mode:e.target.value as StrategyDraft['signal_mode']})}><option value="either">Either crossover; combine for Extreme {label(draft.direction)}</option><option value="both_with_today">Both crossovers, at least one this session</option></select></label>
          {period('ema_lookback',`EMA ${label(draft.direction)} · recent sessions`)}{period('macd_lookback',`MACD ${label(draft.direction)} · recent sessions`)}
          <label className={c.check}><input type="checkbox" checked={draft.require_above} onChange={e=>set({require_above:e.target.checked})}/>Require indicators to remain {draft.direction==="sell"?"below":"above"} today</label>
        </fieldset>
        <div className={c.actions}><Button type="submit" disabled={busy}>{save.isPending?"Saving…":"Save strategy and scan"}</Button><Button type="button" variant="secondary" disabled={busy} onClick={e=>{if(e.currentTarget.form?.reportValidity())preview.mutate(null);}}>Preview</Button></div>
      </form>
      <section className={`${s.results} ${settingsOpen?"":c.fullWidth}`} aria-label="Strategy results" aria-busy={busy}>
        {message&&<p className={c.message} role="status">{message}</p>}
        {busy&&<p role="status">{save.isPending?"Saving strategy and recent history…":"Working…"}</p>}
        <SignalResults key={JSON.stringify([selected,batchRevision,displayed?.asof])}
          user={user} busy={busy} selected={selected} batchRevision={batchRevision} displayed={displayed} source={source} recipient={recipient}/>
        {displayed?.ranked_universe&&<RankedShortlist result={displayed}/>}
        {rangeErrors.length>0&&<details><summary>Unavailable sessions ({rangeErrors.length})</summary><ul>{rangeErrors.map(error=><li key={error}>{error}</li>)}</ul></details>}
        {savedStrategy&&<CrossoverHistory key={JSON.stringify([savedStrategy.id,savedStrategy.revision,historyRange])} busy={busy} user={user} strategy={savedStrategy} range={historyRange} clearRange={()=>setHistoryRange(null)} recipient={recipient}/>}
        <details className={`surface ${c.fold}`}><summary>Saved session history</summary><div className={s.resultHead}><div><p>Recent sessions are retained for later review. Each rule version has its own history.</p></div></div>
          {history.isError?<State error>{history.error.message}</State>:!selected?<State>Select or save a strategy to see its history.</State>:!history.data?.length?<State>No saved scans yet. Run the strategy to capture recent sessions.</State>:<div className="table-scroll"><table><thead><tr><th>Session</th><th>Matches</th><th>Rule version</th><th>Email</th><th>View</th></tr></thead><tbody>{history.data.map(h=><tr key={h.asof+h.revision}><td>{h.asof}</td><td>{h.matches}</td><td><span title={h.revision}>{h.revision.slice(0,8)}</span></td><td>{h.email_error?<span title={h.email_error}>Failed · retry available</span>:h.emailed_at?'Sent':'Not sent'}</td><td><Button variant="ghost" disabled={busy} onClick={()=>load.mutate(h)}>View scan</Button></td></tr>)}</tbody></table></div>}
        </details>
        <details className={`surface ${c.fold}`}><summary>Scan summary</summary>
          <div className={s.stats}><div><span>Completed price session</span><strong>{displayed?.asof??"—"}</strong></div><div><span>{label(displayed?.direction??draft.direction)} signals</span><strong>{displayed?.rows.filter(r=>r.signal===(displayed?.direction??draft.direction)).length??0}</strong></div><div><span>Extreme {label(displayed?.direction??draft.direction)} signals</span><strong>{displayed?.rows.filter(r=>r.signal===`extreme_${displayed?.direction??draft.direction}`).length??0}</strong></div></div>
        <p className={s.note}>Signals use completed trading sessions and the stored daily prices. Missing history never counts as an observed crossover. Signals are strategy labels for research.</p>
        </details>
      </section>
    </div>
  </>;
}
