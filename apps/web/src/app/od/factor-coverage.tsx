"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { State } from "@/components/presentation";
import { api } from "@/lib/api";
import { factors, pillars } from "../dashboard/ranker-model";

type Factor = { tab: string; factor: string; available: number; pending: string[] };
type Report = { session: string | null; members: number; factors: Factor[] };
const labels = new Map<string, string>([
  ...Object.values(factors).flat().map(([key, label]) => [key, label] as const),
  ...pillars.flatMap(([, , , items]) => items),
]);

export function FactorCoverage({ user }: { user: string }) {
  const [chosen, setChosen] = useState("");
  const query = useQuery({
    queryKey: ["od", user, "factor-coverage"],
    queryFn: () => api<Report>("/admin/factor-coverage"),
    refetchInterval: 60_000,
  });
  const report = query.data;
  const selected = report?.factors.find(item => item.factor === chosen) ?? report?.factors[0];
  return <section id="factor-coverage" className="surface chart-pad">
    <h2>After-close factor coverage</h2>
    {query.isError ? <State error>{query.error.message}</State> :
      query.isPending ? <State>Loading factor coverage…</State> :
      report && selected ? <>
        <p className="subtle">{report.session} · {report.members} Nifty 500 stocks</p>
        <label>Factor <select value={selected.factor} onChange={event => setChosen(event.target.value)}>
          {Array.from(new Set(report.factors.map(item => item.tab))).map(tab =>
            <optgroup key={tab} label={tab}>{report.factors.filter(item => item.tab === tab).map(item =>
              <option key={item.factor} value={item.factor}>{labels.get(item.factor) ?? item.factor} ({item.pending.length} pending)</option>
            )}</optgroup>
          )}
        </select></label>
        <p aria-live="polite">{selected.available} available · {selected.pending.length} pending</p>
        {selected.pending.length > 0 && <details key={selected.factor} open={selected.pending.length <= 15}>
          <summary>Pending tickers ({selected.pending.length})</summary>
          <p>{selected.pending.join(", ")}</p>
        </details>}
      </> : <p>No after-close factor report yet.</p>}
  </section>;
}
