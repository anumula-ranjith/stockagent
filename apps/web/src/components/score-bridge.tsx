export function ScoreBridge({entries,total}:{entries:{label:string;delta:number|null|undefined}[];total:number|null}) {
  let running=50;
  const steps=entries.map(({label,delta})=>{
    const from=running;
    running+=delta??0;
    return {label,from,to:running,text:delta==null?"—":(delta>0?"+":"")+delta.toFixed(1),tone:delta!=null&&delta<0?"negative":"positive"};
  });
  const min=Math.min(40,...steps.map(s=>s.to),total??50);
  const max=Math.max(60,...steps.map(s=>s.to),total??50);
  const rows=[{label:"Neutral",from:min,to:50,text:"50",tone:"base"},...steps,
    {label:"Composite",from:min,to:total??min,text:total==null?"—":total.toFixed(0),tone:"total"}];
  return <div className="scoreBridge">{rows.map(row=><div className="bridgeRow" key={row.label}><span>{row.label}</span>
    <div className="bridgeTrack"><i data-tone={row.tone} style={{left:100*(Math.min(row.from,row.to)-min)/(max-min)+"%",width:100*Math.abs(row.to-row.from)/(max-min)+"%"}}/></div><b>{row.text}</b></div>)}</div>;
}

