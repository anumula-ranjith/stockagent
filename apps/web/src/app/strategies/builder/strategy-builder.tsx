"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";
import { State, SignInNotice } from "@/components/presentation";
import { useSession } from "@/components/providers";
import { TechnicalScreenFields } from "@/components/technical-screen-fields";
import { UniverseFilters } from "@/components/universe-filters";
import { CandleField, RangeFields } from "@/components/screen-fields";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api";
import { savedScreen, type ScreenFilters } from "@/lib/screen-filters";
import { newStrategy, strategyBody, strategyDraft, type Strategy, type StrategyResult } from "@/lib/strategy-types";
import styles from "../../screener/screener.module.css";

export function StrategyBuilder({initialId}:{initialId:string}) {
  const session=useSession();
  if (session.isPending) return <State>Checking your session…</State>;
  if (!session.data) return <SignInNotice next="/strategies/builder">Sign in to build strategies.</SignInNotice>;
  return <Builder key={session.data.id+initialId} user={session.data.id} initialId={initialId}/>;
}

function Builder({user,initialId}:{user:string;initialId:string}) {
  const [id,setId]=useState(initialId);
  const list=useQuery({queryKey:["strategies",user],queryFn:()=>api<{strategies:Strategy[]}>("/strategies"),refetchInterval:60000});
  const custom=list.data?.strategies.filter(row=>row.is_custom)??[];
  const selected=custom.find(row=>row.id===id);
  return <>
    <div className="page-title"><h1>{selected?.name??"Strategy Builder"}</h1><p>Everyone signed in can open a saved screener and see the signals from its shared rules.</p></div>
    <label className="field">Saved custom strategies<select value={id} onChange={event=>setId(event.target.value)}>
      <option value="">New strategy</option>{custom.map(row=><option key={row.id} value={row.id}>{row.name}</option>)}
    </select></label>
    {list.isError?<State error>{list.error.message}</State>:list.isPending?<State>Loading strategies…</State>:
      id&&!selected?<State error>Strategy unavailable. Choose a saved strategy.</State>:
      <Editor key={id} user={user} selected={selected} select={setId}/>}
  </>;
}

function Editor({user,selected,select}:{user:string;selected?:Strategy;select:(id:string)=>void}) {
  const client=useQueryClient();
  const id=selected?.id;
  const readOnly=!!selected && (!selected.can_edit || selected.config.signal_mode!=="custom_screen");
  const [name,setName]=useState(selected?.name??"");
  const [screen,setScreen]=useState(()=>selected?strategyDraft(selected).screen:savedScreen(user));
  const [previewResult,setResult]=useState<StrategyResult|null>(null);
  const body=()=>strategyBody({...newStrategy(),...(selected?strategyDraft(selected):{enabled:false}),
    name:name.trim(),screen,signal_mode:"custom_screen",top_combined:null});
  const preview=(config:ReturnType<typeof body>["config"],signal?:AbortSignal)=>api<StrategyResult>("/strategies/preview",
    {method:"POST",signal,body:JSON.stringify(config)});
  const options=useQuery({queryKey:["strategy-builder-catalog",user],enabled:!readOnly,queryFn:({signal})=>preview(
    {...strategyBody(newStrategy()).config,signal_mode:"custom_screen"},signal)});
  const savedMatches=useQuery({
    queryKey:["custom-strategy-matches",user,id,selected?.revision],enabled:!!selected,
    queryFn:({signal})=>preview(selected!.config,signal),refetchInterval:60000,
  });
  const result=previewResult??savedMatches.data;
  const action=useMutation({mutationFn:async(save:boolean)=>{
    const input=body();
    if (!save) return preview(input.config);
    const saved=await api<Strategy>(id?"/strategies/"+id:"/strategies",{method:id?"PUT":"POST",body:JSON.stringify(input)});

    client.setQueryData<{strategies:Strategy[]}>(["strategies",user],current=>current&&
      ({...current,strategies:[...current.strategies.filter(row=>row.id!==saved.id),{...saved,can_edit:true}]}));
    await client.invalidateQueries({queryKey:["strategies",user]});
    await client.invalidateQueries({queryKey:["custom-strategy-matches",user,saved.id]});
    select(saved.id);
    return null;
  },onSuccess:(scan)=>setResult(scan)});
  const change=(patch:Partial<ScreenFilters>)=>{setScreen(current=>({...current,...patch}));setResult(null);action.reset();};
  const crossover=!!selected && selected.config.signal_mode!=="custom_screen";
  const metrics=result?.technical_catalog.filter(item=>result.condition_metrics?.includes(item.key))??[];
  return <>
    {!readOnly&&<fieldset disabled={action.isPending}>
      <UniverseFilters draft={screen} set={change} data={options.data}/>
      <form className={styles.filter} onSubmit={event=>{event.preventDefault();action.mutate(true);}}>
        <label className="field">Strategy name<input maxLength={80} value={name} onChange={event=>setName(event.target.value)}/></label>
        <Button type="button" variant="secondary" onClick={()=>change(savedScreen(user))}>Load saved screener filters</Button>
        <fieldset><legend>Price and candle filters</legend><RangeFields screen={screen} change={change}/><CandleField screen={screen} change={change}/></fieldset>
        {options.isError&&<State error>{options.error.message}</State>}
        <TechnicalScreenFields screen={screen} change={change} catalog={options.data?.technical_catalog??[]}/>
        <div className={styles.actions}>
          <Button type="button" variant="secondary" onClick={event=>{
            if (event.currentTarget.form?.reportValidity()) action.mutate(false);
          }}>Preview matches</Button>
          <Button type="submit" disabled={!name.trim()}>Save strategy</Button>
        </div>
      </form>
    </fieldset>}
    {action.isPending&&<p role="status">Working…</p>}
    {action.isError&&<State error>{action.error.message}</State>}
    {action.isSuccess&&action.variables&&<p role="status">Strategy saved.</p>}
    {selected && savedMatches.isLoading && <State>Loading saved strategy signals…</State>}
    {savedMatches.isError && <State error>{savedMatches.error.message}</State>}
    {result&&<section className="surface"><h2>{previewResult?"Preview matches":"Saved strategy signals"}</h2><p>{result.asof} · {result.rows.length} matches</p>
      {result.quote_warning&&<p>{result.quote_warning}</p>}
      {result.provisional&&<p>Provisional prices</p>}
      {result.rows.length?<div className="table-scroll"><table><thead><tr><th>Ticker</th><th>Company</th><th>Close</th>{crossover&&<><th>Signal</th><th>EMA crossover</th><th>MACD crossover</th></>}
        {metrics.map(item=><th key={item.key}>{item.label} ({item.unit})</th>)}</tr></thead>
        <tbody>{result.rows.map(row=><tr key={row.ticker}><td><Link href={`/stocks/${encodeURIComponent(row.ticker)}`}>{row.ticker}</Link></td>
          <td>{row.company_name}</td><td>{row.close}</td>{crossover&&<><td>{row.signal.replaceAll("_"," ")}</td><td>{row.ema_crossover_date??"—"}</td><td>{row.macd_crossover_date??"—"}</td></>}{metrics.map(item=><td key={item.key}>{row.technical?.[item.key]??"—"}</td>)}</tr>)}</tbody></table></div>:<State>No stocks matched these conditions.</State>}
    </section>}
  </>;
}
