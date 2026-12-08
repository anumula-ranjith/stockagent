"use client";

import {ScoreBridge} from "@/components/score-bridge";
import dynamic from "next/dynamic";
import { useQuery } from "@tanstack/react-query";
import { State } from "@/components/presentation";
import { agents, agentLabels, api, type HistoryPoint } from "@/lib/api";
import { dateLabel } from "@/lib/utils";
import styles from "../stocks/[ticker]/agent-analysis.module.css";

const HistoryChart = dynamic(() => import("@/components/research-charts").then(module => module.HistoryChart), { ssr: false });
const descriptions = {
  technical: "Position of the adjusted close within its 63-session closing range. A score of 100 marks the high.",
  sentiment: "Average news tone over seven calendar days, weighted by headline count. A score of 50 is neutral.",
  momentum: "Percentile of the latest 21-session return against this stock’s previous 252 rolling returns.",
  fundamental: "EPS beats across the last four reported quarters. Each beat earns 25 points and a match earns half credit.",
};

function ring(score: number | null | undefined, color: string) {
  return `conic-gradient(${color} ${score ?? 0}%, var(--line-soft) 0)`;
}

export function UsAgentReadings({ ticker, composite = false }: { ticker: string; composite?: boolean }) {
  const query = useQuery({
    queryKey: ["us-agent-history", ticker],
    queryFn: ({ signal }) => api<HistoryPoint[]>(`/us/stock/${ticker}/agents`, { signal }),
    staleTime: 900_000,
  });
  if (query.isPending) return <State>Loading US agent readings…</State>;
  if (query.isError) return <State error>{query.error.message} <button onClick={() => void query.refetch()}>Retry</button></State>;
  const latest = query.data.at(-1)?.date;
  const readings = query.data.filter(point => point.date === latest);
  if (composite) {
    const scores = readings.flatMap(point => point.score == null ? [] : [point.score]);
    const mean = scores.length ? Math.round(scores.reduce((a, b) => a + b, 0) / scores.length) : null;
    return <aside className="card compositePanel"><h2>Composite score</h2>
      <div className="ring-wrap"><div className="scoreRing" style={{background: ring(mean, "var(--brand)")}}>
        <div><b>{mean ?? "—"}</b><small>out of 100</small></div></div>
        <div className="rank"><b>{ticker}</b><span>{latest && dateLabel(latest)}</span></div></div>
      <ScoreBridge total={mean} entries={agents.map(agent=>{
        const value=readings.find(point=>point.agent===agent)?.score;
        return {label:agentLabels[agent],delta:value==null?null:(value-50)/scores.length};
      })}/>
      <p className="note">Equal-weight average of the {scores.length} available agent readings.</p>
    </aside>;
  }
  return <>
    <section id="agents" className={styles.section} aria-label="Four-agent analysis">
      <div className={styles.intro}><h2>Agent readings</h2>{latest && <span>Market close · {dateLabel(latest)}</span>}</div>
      <div className={styles.agents}>{agents.map(agent => {
        const score = readings.find(point => point.agent === agent)?.score;
        return <article key={agent} data-agent={agent} className={styles.agent}>
          <div className={styles.heading}><h3>{agentLabels[agent]}</h3><div className="miniRing" aria-label={agentLabels[agent] + " score out of 100"} style={{background:ring(score,"var(--agentColor)")}}>
            <strong>{score == null ? "—" : Math.round(score)}</strong>
          </div></div>
          <p className={styles.reading}>{descriptions[agent]}</p>
          {score == null && <small>Insufficient data for this reading.</small>}
        </article>;
      })}</div>
    </section>
    <section className="surface" id="history"><div className="surface-top"><h2 className="section-title">Agent score history</h2><small>Last 90 trading sessions</small></div>
      <div className="chart-pad"><HistoryChart points={query.data}/></div>
    </section>
  </>;
}
