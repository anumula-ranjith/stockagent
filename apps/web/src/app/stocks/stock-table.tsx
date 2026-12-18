"use client";

import { useQueries, useQuery } from "@tanstack/react-query";
import type { ColumnDef } from "@tanstack/react-table";
import { parseAsString, useQueryStates } from "nuqs";
import Link from "next/link";
import { useMemo } from "react";
import { DataTable } from "@/components/data-table";
import { State } from "@/components/presentation";
import { StockTicker } from "@/components/stock-ticker";
import { useSession } from "@/components/providers";
import { agentLabels, agents, api, type Agent, type ScoreRow, type NSEListing } from "@/lib/api";

type Stock = NSEListing & Partial<Record<Agent, number | null>>;
const board = (s: Stock) => s.series?.startsWith("S") ? "SME" : "Main board";
const baseColumns: ColumnDef<Stock>[] = [
  { accessorKey: "ticker", header: "Ticker", cell: ({ row: {original: s} }) => <div className="stock-identity">
    <StockTicker ticker={s.ticker}/>
    <span className="stock-description">{s.company_name}</span></div> },
  { accessorFn: board, id:"board", header:"Board" },
  { accessorKey:"live_price", header:"Angel One · LTP", cell: ({row:{original:s}})=>s.live_price != null ?
    <div><strong>{s.live_price.toLocaleString("en-IN",{style:"currency",currency:"INR"})}</strong>
    <div className="subtle">{s.live_time?.slice(11,19)} IST</div></div> : <span className="subtle">No live trade</span> },
  { accessorKey:"official_close", header:"Official NSE close", cell: ({row:{original:s}})=>s.official_close != null ?
    <div><strong>{s.official_close.toLocaleString("en-IN",{style:"currency",currency:"INR"})}</strong>
    <div className="subtle">{s.last_trade}</div></div> : <span className="subtle">Awaiting close</span> },
  { id:"indicators", header:"Technicals", cell: ({row})=><Link className="text-link" prefetch={false}
    href={"/stocks/"+encodeURIComponent(row.original.ticker)+"#indicators"}>Indicators ↗</Link> },
  { accessorKey: "sector", header: "Sector", cell: ({ row }) => row.original.sector || "—" },
  { accessorKey: "industry", header: "Industry", cell: ({ row }) => row.original.industry || "—" },
];
const columnsWithScores: ColumnDef<Stock>[] = [
  ...baseColumns,
  ...agents.map(agent => ({
    accessorFn: (row: Stock) => row[agent] ?? undefined, id: agent, header: agentLabels[agent],
    cell: ({ row }: { row: { original: Stock } }) => row.original[agent]?.toFixed(1) ?? "—",
  })),
];

export function StockTable() {
  const session = useSession();
  const [{ q, sector, segment, quotes }, setFilters] = useQueryStates({
    quotes: parseAsString.withDefault(""),
    segment: parseAsString.withDefault(""),
    q: parseAsString.withDefault(""), sector: parseAsString.withDefault(""),
  });
  const universe = useQuery({
    queryKey: ["nse-directory"], refetchInterval:300000, refetchIntervalInBackground:true, queryFn: ({ signal }) => api<NSEListing[]>("/universe?all_nse=true", { signal }),
  });
  const scoreData = useQueries({ queries: agents.map(agent => ({
    queryKey: ["agent", agent, session.data?.id], enabled: !!session.data,
    queryFn: ({ signal }: { signal: AbortSignal }) => api<ScoreRow[]>("/agents/" + agent, { signal }),
  })) });
  const scores = scoreData.map(query => query.data);
  const universeRows = universe.data;
  const sectors = useMemo(() => Array.from(new Set((universeRows ?? []).flatMap(row => row.sector ? [row.sector] : []))).sort(), [universeRows]);
  const maps = scores.map(rows => new Map(rows?.map(row => [row.ticker, row.score])));
  const term = q.trim().toLowerCase();
  const rows = (universeRows ?? []).filter(row =>
    (!quotes || (quotes==="live" ? row.live_price!=null : row.live_price==null)) &&
    (!segment || board(row) === segment) &&
    (!sector || row.sector === sector) && [row.ticker, row.company_name, row.symbol, row.industry, row.sector].some(value => value?.toLowerCase().includes(term))
  ).map(row => Object.assign({}, row, Object.fromEntries(agents.map((agent, idx) => [agent, maps[idx].get(row.ticker)]))) as Stock);
  return <div className="surface">
    <div className="filters">
      <label className="field">Search
        <input type="search" value={q} onChange={event => void setFilters({ q: event.target.value })}
          placeholder="Company, ticker or industry"/>
      </label>
      <label className="field">Board
        <select value={segment} onChange={event => void setFilters({segment:event.target.value})}>
          <option value="">All NSE stocks</option><option>Main board</option><option>SME</option>
        </select>
      </label>
      <label className="field">Angel One
        <select value={quotes} onChange={event => void setFilters({quotes:event.target.value})}>
          <option value="">All prices</option><option value="live">Live today</option><option value="pending">Missing live price</option>
        </select>
      </label>
      <label className="field">Sector
        <select value={sector} onChange={event => void setFilters({ sector: event.target.value })}>
          <option value="">All sectors</option>{sectors.map(value => <option key={value}>{value}</option>)}
        </select>
      </label>
    </div>
    <div className="surface-top"><strong>{rows.length} stocks · {rows.filter(r=>r.live_price != null).length} live · 5 min refresh</strong>
      {session.data ? scoreData.some(query => query.isError) && <span className="subtle">Some agent scores are unavailable.</span>
        : <Link href="/login?next=%2Fstocks" className="text-link">Sign in to compare agent scores</Link>}</div>
    {universe.isError ? <State error>{universe.error.message}</State> : !universe.data ? <State>Loading stocks…</State>
      : <DataTable data={rows} columns={session.data ? columnsWithScores : baseColumns} label="NSE stock universe" empty="No stocks match these filters."/>}
  </div>;
}
