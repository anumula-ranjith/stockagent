"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useSession } from "@/components/providers";
import { State, SignInNotice } from "@/components/presentation";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api";
import { FactorCoverage } from "./factor-coverage";

type Quote = {ticker: string; state: string; price: number | null; time: string | null};
type Snapshot = {
  members: number; pending?: string[]; received?: number;
  priced?: number; written?: number; missing?: string[]; rows?: Quote[]; latest_trade_at?: string;
};
type Run = {
  id: string; status: string; trade_date: string; created_at: string; finished_at?: string;
  next_attempt_at?: string; error?: string;
  stages: {name: string; status: string; result?: Snapshot}[];
};
type Runs = {items: Run[]};
const active = (status?: string) => ["queued", "running", "retrying"].includes(status ?? "");
const stamp = (value?: string | null) => value ? new Date(value).toLocaleString("en-IN", {timeZone: "Asia/Kolkata"}) : "—";
const rupees = new Intl.NumberFormat("en-IN", {style: "currency", currency: "INR"});

function requestId() {
  // getRandomValues also works on the portal's HTTP LAN address.
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 15) | 64;
  bytes[8] = (bytes[8] & 63) | 128;
  const hex = Array.from(bytes, byte => byte.toString(16).padStart(2, "0")).join("");
  return [hex.slice(0,8), hex.slice(8,12), hex.slice(12,16), hex.slice(16,20), hex.slice(20)].join("-");
}

export function PriceRefresh() {
  const session = useSession();
  if (session.isPending) return <State>Checking access…</State>;
  if (session.isError) return <State error>{session.error.message}</State>;
  if (!session.data) return <SignInNotice next="/od">Sign in to run a price refresh.</SignInNotice>;
  if (!session.data.is_admin) return <State error>Administrator access required.</State>;
  return <RefreshPanel key={session.data.id} user={session.data.id}/>;
}

function RefreshPanel({user}: {user: string}) {
  const client = useQueryClient();
  const key = ["od", user, "angel-live"];
  const intent = useRef<string | null>(null);
  const [filter, setFilter] = useState("all");
  const latest = useQuery({
    queryKey: key,
    queryFn: () => api<Runs>("/admin/runs?pipeline=angel_live&limit=1"),
    refetchInterval: q => active(q.state.data?.items[0]?.status) ? 1200 : 10000,
    refetchIntervalInBackground: true,
  });
  const connection = useQuery({queryKey: ["admin",user,"angel"],
    queryFn: () => api<{connected: boolean}>("/admin/angel-one"), refetchInterval: 10000});
  const start = useMutation({
    mutationFn: () => {
      intent.current ??= requestId();
      return api<Run>("/admin/runs", {method:"POST",
        body: JSON.stringify({pipeline:"angel_live", idempotency_key:intent.current})});
    },
    onSuccess: run => {
      intent.current = null;
      setFilter("all");
      client.setQueryData<Runs>(key, {items:[run]});
      void client.invalidateQueries({queryKey:key});
    },
  });
  const run = latest.data?.items[0];
  useEffect(() => {
    if (run?.status === "success" || run?.status === "partial") {
      for (const name of ["price", "ranker", "nifty-screen", "stock-profile", "stock-indicators"]) {
        void client.invalidateQueries({queryKey: [name]});
      }
    }
  }, [client, run?.id, run?.status]);
  const snapshot = run?.stages.find(stage => stage.name === "angel_quotes")?.result;
  const rows = snapshot?.rows;
  const filtered = rows?.filter(row => filter === "all" || filter === row.state);
  return <div className="stack">
    <section className="surface chart-pad">
      <p>Angel One connection · {connection.isPending ? "Checking…" : connection.isError ? "Status unavailable" : connection.data.connected ? "Connected" : "Reconnect in Admin"}</p>
      <Button disabled={start.isPending || latest.isPending || active(run?.status) || !connection.data?.connected}
        onClick={() => start.mutate()}>{start.isPending ? "Submitting…" : "Run Angel One price update"}</Button>
      {" "}<Link href="/admin" className="text-link">Manage connection</Link>
      {start.isError && <State error>{start.error.message}</State>}
    </section>
    <FactorCoverage user={user}/>
    {latest.isError && <State error>{latest.error.message}</State>}
    {latest.isPending ? <State>Loading latest run…</State> : !run ? <State>No manual price refresh recorded yet.</State> :
      <section className="surface chart-pad">
        <h2>Latest refresh · {run.trade_date}</h2>
        <p role="status">{run.status} · Submitted {stamp(run.created_at)}
          {run.finished_at && " · Finished " + stamp(run.finished_at)}
          {run.next_attempt_at && " · Next retry " + stamp(run.next_attempt_at)}</p>
        {run.error && <State error>{run.error}</State>}
        {run.stages.length > 0 && <p>{run.stages.map(stage => (stage.name === "angel_quotes" ? "Fetch and save quotes" : "Refresh dashboard cache") + " · " + stage.status).join(" / ")}</p>}
        {snapshot && <>
          <div className="metrics">
            <Metric label="Stocks in scope" value={snapshot.members}/>
            <Metric label="Checked" value={snapshot.pending ? snapshot.members - snapshot.pending.length : snapshot.members}/>
            {snapshot.pending && <><Metric label="Awaiting check" value={snapshot.pending.length}/><Metric label="Valid quotes received" value={snapshot.received}/></>}
            {rows && <><Metric label="Updated this run" value={snapshot.written}/><Metric label="Previously saved" value={rows.filter(r => r.state === "previously saved").length}/>
              <Metric label="Missing today's price" value={snapshot.missing?.length}/></>}
          </div>
          {snapshot.pending && snapshot.pending.length > 0 && <details><summary>Tickers awaiting a check ({snapshot.pending.length})</summary><p>{snapshot.pending.join(", ")}</p></details>}
          {rows && <>
            <p>{snapshot.priced} of {snapshot.members} have a same-day price. Latest exchange trade · {stamp(snapshot.latest_trade_at)}</p>
            <label className="field">Show stocks<select value={filter} onChange={e => setFilter(e.target.value)}>
              {["all","updated","previously saved","missing"].map(s => <option key={s} value={s}>{s}</option>)}
            </select></label>
            {filtered?.length ? <div style={{maxHeight:"28rem", overflow:"auto"}}><table><thead><tr>
              <th scope="col">Ticker</th><th scope="col">Status</th><th scope="col">Last price</th><th scope="col">Exchange trade (IST)</th>
            </tr></thead><tbody>{filtered.map(row => <tr key={row.ticker}><td>{row.ticker}</td><td>{row.state}</td>
              <td>{row.price === null ? "—" : rupees.format(row.price)}</td><td>{stamp(row.time)}</td></tr>)}</tbody></table></div>
              : <p>No stocks match this status.</p>}
          </>}
        </>}
      </section>}
  </div>;
}

function Metric({label,value}: {label:string;value?:number}) {
  return <div className="metric"><span>{label}</span><strong>{value ?? "—"}</strong></div>;
}
