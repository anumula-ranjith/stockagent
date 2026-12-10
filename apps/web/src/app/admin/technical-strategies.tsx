"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api";
import s from "./portal.module.css";

type Signal = {side:string;ticker:string;ema_crossover_date:string|null;macd_crossover_date:string|null};
type Status = {trade_date:string|null;captured_at:string|null;attempted_at:string|null;detail:string|null;
  summary:{members:number;signals:Signal[]}|null};

export function TechnicalStrategies({user}:{user:string}) {
  const client = useQueryClient();
  const key = ["admin",user,"technical-strategies"];
  const path = "/admin/technical-strategies";
  const status = useQuery({queryKey:key,queryFn:()=>api<Status>(path),refetchInterval:30000});
  const run = useMutation({mutationFn:()=>api<Status>(path,{method:"POST"}),onSuccess:data=>{
    client.setQueryData(key,data);
    void client.invalidateQueries({queryKey:["strategy-latest"]});
  }});
  const data = status.data;
  const summary = data?.summary;
  return <section aria-labelledby="technical-run-title">
    <div className={s.row}><div><h2 id="technical-run-title">Technical strategies</h2>
      <p>Refresh Nifty 500 quotes from Angel One and run the saved buy and sell crossover rules.</p></div>
      <Button disabled={run.isPending} onClick={()=>run.mutate()}>{run.isPending?"Fetching quotes and scanning…":"Refresh quotes and run scans"}</Button></div>
    {(run.error || status.error || data?.detail) && <p role="alert">{run.error?.message || status.error?.message || data?.detail}</p>}
    {status.isLoading && <p>Loading latest run…</p>}
    {data && !summary && <p>No completed strategy refresh yet.</p>}
    {summary && <>
      <p>Trading session {data?.trade_date} · Captured {new Date(data!.captured_at!).toLocaleString("en-IN",{timeZone:"Asia/Kolkata"})} IST</p>
      <div className={s.cards}>{[["Stocks scanned",summary.members],...["Buy","Sell"].map(side=>[side+" signals",summary.signals.filter(row=>row.side===side).length])].map(([title,value])=>
        <div key={title} className={s.card}><span>{title}</span><strong>{value}</strong></div>)}</div>
      {summary.signals.length ? <div className="table-scroll"><table><thead><tr><th>Signal</th><th>Stock</th><th>EMA crossover</th><th>MACD crossover</th></tr></thead>
        <tbody>{summary.signals.map(row=><tr key={row.side+row.ticker}><td>{row.side}</td>
          <td><a href={"/stocks/"+encodeURIComponent(row.ticker)}>{row.ticker}</a></td><td>{row.ema_crossover_date??"—"}</td><td>{row.macd_crossover_date??"—"}</td></tr>)}</tbody></table></div>
        : <p>No stocks matched either crossover strategy.</p>}
    </>}
  </section>;
}
