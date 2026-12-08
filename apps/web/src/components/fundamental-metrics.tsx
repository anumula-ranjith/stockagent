type Group = "Valuation" | "Growth" | "Profitability" | "Income";
type Metric = {label:string; value:string; group:Group};

export function FundamentalMetrics({metrics}:{metrics:Metric[]}) {
  return <details open className="card financialCard">
    <summary>Valuation, growth and profitability</summary>
    <div className="financialGroups">{(["Valuation","Growth","Profitability","Income"] as const).map(group=>{
      const rows=metrics.filter(metric=>metric.group===group);
      return rows.length>0 && <section key={group} data-group={group}><h3>{group}</h3>
        <dl>{rows.map(row=><div key={row.label}><dt>{row.label}</dt><dd>{row.value}</dd></div>)}</dl>
      </section>;
    })}</div>
  </details>;
}
