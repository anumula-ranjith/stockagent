"use client";

import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import type { ColumnDef } from "@tanstack/react-table";
import Link from "next/link";
import { Area, AreaChart, ResponsiveContainer, Tooltip, ReferenceLine, XAxis, YAxis } from "recharts";
import { DataTable } from "@/components/data-table";
import { State } from "@/components/presentation";
import { Button } from "@/components/ui/button";
import { api, ApiError } from "@/lib/api";
import { inr, signed } from "@/lib/personal-types";

type Trade = {ticker:string;entry:string;cost:number;date:string;price:number;days:number;pnl:number;pct:number;
  stop:number;target:number;reason:string|null};
type Summary = {
  stop_pct:number; target_pct:number;
  realized:number; unrealized:number; invested:number; wins:number;
  curve:{day:string;pnl:number}[];
};
type Report = Summary & {
  earliest:string; latest:string; start:string; end:string; members:number; provisional_at?:string;
  positions:Trade[]; closed:Trade[];
  comparison?:Summary & {positions:number;closed:number};
};

const tone = (n:number) => n>0?"var(--long)":n<0?"var(--short)":"var(--ink)";
const date = (day:string) => new Date(day+"T00:00:00").toLocaleDateString("en-IN",{day:"numeric",month:"short",year:"2-digit"});
function columns(closed:boolean,stop:number,target:number):ColumnDef<Trade>[] {
  return [
    {accessorKey:"ticker",header:"Stock",cell:({row})=><Link href={"/stocks/"+encodeURIComponent(row.original.ticker)}>{row.original.ticker}</Link>},
    {accessorKey:"entry",header:"Buy date",cell:({row})=>date(row.original.entry)},
    {accessorKey:"cost",header:"Buy price",cell:({row})=>inr.format(row.original.cost)},
    {accessorKey:"date",header:closed?"Sell date":"Price date",cell:({row})=>date(row.original.date)},
    {accessorKey:"price",header:closed?"Sell price":"Last price",cell:({row})=>inr.format(row.original.price)},
    {accessorKey:"stop",header:`Stop −${stop}%`,cell:({row})=><span style={{color:tone(-1)}}>{inr.format(row.original.stop)}</span>},
    {accessorKey:"target",header:`Target +${target}%`,cell:({row})=><span style={{color:tone(1)}}>{inr.format(row.original.target)}</span>},
    ...(closed?[{accessorKey:"reason",header:"Exit reason"}]:[]),
    {accessorKey:"days",header:"Days held"},
    {accessorKey:"pnl",header:"P&L",cell:({row})=><strong style={{color:tone(row.original.pnl)}}>{signed(row.original.pnl)}</strong>},
    {accessorKey:"pct",header:"Return",cell:({row})=><span style={{color:tone(row.original.pct)}}>{row.original.pct.toFixed(2)}%</span>},
  ];
}
const levels=(s:Summary)=>`−${s.stop_pct}% / +${s.target_pct}%`;
const winRate=(wins:number,count:number)=>count?(100*wins/count).toFixed(1)+"%":"—";

export function CrossoverBacktest({user}:{user:string}) {
  const [range,setRange]=useState("");
  const [runs,setRuns]=useState(["4,12"]);
  const [closed,setClosed]=useState(false);
  const [search,setSearch]=useState("");
  const report=useQuery({
    queryKey:["strategies",user,"crossover-backtest",range],
    queryFn:({signal})=>api<Report>("/strategies/crossover-backtest"+range,{signal}),
    refetchInterval:range.includes("end=")?false:60000,
    refetchOnWindowFocus:query=>query.state.error?"always":!range.includes("end="),
    refetchOnReconnect:true,
    retry:(attempt,error)=>attempt<2 && (error instanceof TypeError ||
      (error instanceof ApiError && [405,502,503,504].includes(error.status))),
    retryDelay:attempt=>3000*(attempt+1),
  });
  const r=report.data;
  const baseline=r?.comparison;
  const tableColumns=useMemo(()=>columns(closed,r?.stop_pct??4,r?.target_pct??12),[closed,r?.stop_pct,r?.target_pct]);
  const total=r?r.realized+r.unrealized:0;
  const delta=baseline?total-(baseline.realized+baseline.unrealized):0;
  const rows= r?(closed?r.closed:r.positions).filter(t=>t.ticker.includes(search.trim().toUpperCase())):[];
  return <div className="grid min-w-0 gap-4">
    <form className="surface flex flex-wrap items-end gap-3 p-5" onSubmit={event=>{
      event.preventDefault();
      const params=new URLSearchParams();
      const data=new FormData(event.currentTarget);
      for(const [key,value] of data) if(value && key!=="baseline") params.set(key,String(value));
      const [stop,target]=String(data.get("baseline")).split(",");
      params.set("compare_stop",stop);
      params.set("compare_target",target);
      if(r) {
        const key=[r.stop_pct,r.target_pct].join(",");
        setRuns(prev=>prev.includes(key)?prev:[...prev,key]);
      }
      const next=params.size?"?"+params:"";
      if(next===range) void report.refetch();
      else setRange(next);
    }}>
      <label className="field">Start date<input type="date" name="start" min={r?.earliest} max={r?.latest}/></label>
      <label className="field">End date<input type="date" name="end" min={r?.earliest} max={r?.latest}/></label>
      <label className="field">Stop-loss (%)<input required type="number" name="stop_pct" defaultValue="4" min="0.01" max="99.99" step="0.01"/></label>
      <label className="field">Profit target (%)<input required type="number" name="target_pct" defaultValue="12" min="0.01" max="10000" step="0.01"/></label>
      <label className="field">Compare against<select name="baseline" defaultValue="4,12">
        {Array.from(new Set(r?[...runs,[r.stop_pct,r.target_pct].join(",")]:runs)).map(key=>{
          const [stop,target]=key.split(",");
          return <option key={key} value={key}>−{stop}% / +{target}%{key==="4,12"?" (default)":""}</option>;
        })}
      </select></label>
      <Button type="submit" disabled={report.isFetching}>{report.isFetching?"Calculating…":"Run backtest"}</Button>
      <Button type="reset" variant="secondary" onClick={()=>{
        if(range) setRange("");
        else if(!report.isFetching) void report.refetch();
      }}>Reset defaults</Button>
      <p className="subtle w-full">Enter positive percentages. Choose the default or an earlier run from this visit to compare both settings on the same prices and dates.</p>
      <p className="subtle w-full">Start with no holdings. Leave the end blank to follow the latest prices every minute. A blank start uses up to 252 sessions.</p>
    </form>
    {report.error&&!report.isFetching&&<State error>{report.error instanceof ApiError && report.error.status===405
      ? "The server rejected the backtest request (HTTP 405). Select Run backtest to retry. If this continues, check the API route and proxy."
      : report.error.message}</State>}
    {!r&&report.isFetching&&<State>{report.failureCount?"Reconnecting to the backtest service…":"Replaying Nifty 500 buy and sell signals…"}</State>}
    {r&&<>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <strong>{date(r.start)} – {date(r.end)} · {r.curve.length} sessions · {r.members} stocks</strong>
        <span className="subtle">{r.provisional_at?"Provisional Angel One prices · "+new Date(r.provisional_at).toLocaleTimeString("en-IN",{timeZone:"Asia/Kolkata"})+" IST":"Closing prices"}</span>
      </div>
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-5">
        {[
          ["Total P&L",signed(total),tone(total)],
          ["Realized P&L",signed(r.realized),tone(r.realized)],
          ["Open P&L",signed(r.unrealized),tone(r.unrealized)],
          ["Open cost",inr.format(r.invested)],
          ["Closed win rate",winRate(r.wins,r.closed.length)],
        ].map(([title,value,color])=><div key={title} className="surface p-4">
          <span className="subtle">{title}</span><strong className="block mt-1 text-lg break-words" style={{color}}>{value}</strong>
        </div>)}
      </div>
      {baseline&&<section className="surface min-w-0">
        <div className="flex flex-wrap justify-between gap-2 p-4">
          <h2>Exit comparison</h2>
          <strong style={{color:tone(delta)}}>P&L difference {signed(delta)}</strong>
        </div>
        <div className="table-scroll"><table aria-label="Exit comparison">
          <thead><tr>{["Run","Stop / target","Total P&L","Realized","Open P&L","Open cost","Open","Closed","Win rate"].map(h=><th key={h}>{h}</th>)}</tr></thead>
          <tbody>{[r,baseline].map((s,i)=>{
            const count=typeof s.closed==="number"?s.closed:s.closed.length;
            const net=s.realized+s.unrealized;
            return <tr key={i}><td>{i?"Comparison":"Current"}</td><td>{levels(s)}</td>
              <td style={{color:tone(net)}}>{signed(net)}</td><td>{signed(s.realized)}</td><td>{signed(s.unrealized)}</td>
              <td>{inr.format(s.invested)}</td><td>{typeof s.positions==="number"?s.positions:s.positions.length}</td>
              <td>{count}</td><td>{winRate(s.wins,count)}</td></tr>;
          })}</tbody>
        </table></div>
      </section>}
      <section className="surface min-w-0 p-5">
        <h2>Cumulative P&L · ₹</h2>
        <p className="subtle">Current {levels(r)}{baseline&&` · Dashed line ${levels(baseline)}`}</p>
        <ResponsiveContainer width="100%" height={218}>
          <AreaChart data={r.curve.map((point,i)=>({...point,comparison:baseline?.curve[i]?.pnl}))} margin={{top:16,right:22}}>
            <XAxis dataKey="day" tickFormatter={date} minTickGap={32} fontSize={11}/>
            <YAxis width={56} tickFormatter={n=>Number(n).toLocaleString("en-IN",{notation:"compact"})} fontSize={11}/>
            <ReferenceLine y={0} stroke="var(--line-strong)" strokeDasharray="4 4"/>
            <Tooltip contentStyle={{background:"var(--panel)"}} formatter={(n,key)=>[signed(Number(n)),key==="comparison"?"Comparison":"Current"]}/>
            {baseline&&<Area dataKey="comparison" isAnimationActive={false} stroke="var(--s1)" strokeDasharray="5 4" fill="none" strokeWidth={2}/>}
            <Area dataKey="pnl" isAnimationActive={false} stroke={tone(total)} fill={tone(total)} fillOpacity={0.1} strokeWidth={2}/>
          </AreaChart>
        </ResponsiveContainer>
      </section>
      <section className="surface min-w-0">
        <div className="flex items-center flex-wrap gap-2 p-4">
          <Button aria-pressed={!closed} variant={closed?"secondary":"primary"} onClick={()=>setClosed(false)}>Open positions ({r.positions.length})</Button>
          <Button aria-pressed={closed} variant={closed?"primary":"secondary"} onClick={()=>setClosed(true)}>Completed trades ({r.closed.length})</Button>
          <input type="search" className="ml-auto max-w-full" aria-label="Filter trades by ticker" placeholder="Search ticker" value={search} onChange={e=>setSearch(e.target.value)}/>
        </div>
        <DataTable key={String(closed)} data={rows} columns={tableColumns} label={closed?"Completed trades":"Open positions"} empty="No matching trades in this period."/>
      </section>
      <p className="subtle">Simulation only. Buy at the signal close. From the next session, check the open and daily range before a closing Sell signal. A gap below the stop exits at the open. Gains are capped at the selected target. If both levels are touched in unknown order, the stop takes priority. No same-day re-entry.</p>
      <p className="subtle">Intraday quotes and signals are provisional. Open positions use the last available price through the end date. Same-close fills may be optimistic. Current constituents and rules are applied historically. Raw prices exclude adjustments for splits and dividends. No fees, slippage or cash limit.</p>
    </>}
  </div>;
}
