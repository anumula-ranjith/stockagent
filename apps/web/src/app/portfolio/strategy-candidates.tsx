"use client";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import Link from "next/link";
import { api } from "@/lib/api";
import { signalLabel, type Candidate, type Direction } from "@/lib/strategy-types";
import { StockIdentity } from "@/components/stock-identity";
import { State } from "@/components/presentation";
import { Button } from "@/components/ui/button";

export function StrategyCandidates({portfolio,user,review}:{portfolio:string;user:string;review:(ticker:string,direction:Direction)=>void}) {
  const [history,setHistory]=useState(false);
  const query=useQuery({queryKey:["strategy-candidates",user,portfolio],
    queryFn:({signal})=>api<Candidate[]>(`/strategies/portfolio/${portfolio}`,{signal}),refetchInterval:120_000});
  const rows=query.data?.filter(r=>history||r.current||r.details.added_by_user)??[];
  return <section className="surface">
    <div className="surface-top"><div><h2 className="section-title">Strategy candidates</h2><p className="subtle">Saved crossover signals for review · record a trade below when ready</p></div><Link href="/strategies">Manage strategies</Link></div>
    <div style={{padding:"12px 20px"}}><label><input type="checkbox" checked={history} onChange={e=>setHistory(e.target.checked)}/> Include past signals</label></div>
    {query.isError?<State error>{query.error.message}</State>:query.isPending?<State>Loading strategy candidates…</State>:rows.length?<div className="table-scroll"><table><thead><tr><th>Company</th><th>Signal</th><th>Session</th><th>EMA cross</th><th>MACD cross</th><th>Strategy</th><th>Review</th></tr></thead><tbody>{rows.map(row=><tr key={[row.strategy_id,row.revision,row.asof,row.ticker].join(':')}><td><StockIdentity ticker={row.ticker}/></td><td>{signalLabel(row.signal)}{!row.current?' · historical':''}</td><td>{row.asof}</td><td>{row.details.ema_crossover_date??'—'}</td><td>{row.details.macd_crossover_date??'—'}</td><td>{row.strategy_name}</td><td><Button variant="ghost" onClick={()=>review(row.ticker,row.signal.endsWith("sell")?"sell":"buy")}>Prepare {row.signal.endsWith("sell")?"sell":"buy"}</Button></td></tr>)}</tbody></table></div>:<State>No current candidates. Link a strategy to this portfolio and run a scan.</State>}
  </section>;
}
