"use client";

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

export function UsAgentReadings({ ticker }: { ticker: string }) {
  const query = useQuery({
    queryKey: ["us-agent-history", ticker],
    queryFn: ({ signal }) => api<HistoryPoint[]>(`/us/stock/${ticker}/agents`, { signal }),
    staleTime: 900_000,
  });
  if (query.isPending) return <State>Loading US agent readings…</State>;
  if (query.isError) return <State error>{query.error.message} <button onClick={() => void query.refetch()}>Retry</button></State>;
  const latest = query.data.at(-1)?.date;
  const readings = query.data.filter(point => point.date === latest);
  return <>
    <section className={styles.section} aria-label="Four-agent analysis">
      <div className={styles.intro}><h2>Four-agent analysis</h2>{latest && <span>Market close · {dateLabel(latest)}</span>}</div>
      <div className={styles.agents}>{agents.map(agent => {
        const score = readings.find(point => point.agent === agent)?.score;
        return <article key={agent} data-agent={agent} className={styles.agent}>
          <div className={styles.heading}><h3>{agentLabels[agent]}</h3><div className={styles.score}>
            <strong>{score == null ? "—" : Math.round(score)}</strong>{score != null && <small>/ 100</small>}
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
