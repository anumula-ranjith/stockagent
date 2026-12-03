"use client";
import { useState, type FormEvent } from 'react';
import { compileScreenQuery, type CompiledScreen } from '@/lib/screen-language';
import { Button } from '@/components/ui/button';

export function ScreenerQueryBox({us,onRun}:{us:boolean;onRun:(query:CompiledScreen)=>void}) {
  const example=`${us?'SP500':'Nifty500'} EMA9 crossed above EMA21 today`;
  const [text,setText]=useState(example);
  const [error,setError]=useState('');
  let preview:CompiledScreen|undefined;
  try{preview=compileScreenQuery(text,us);}catch{/* Show validation when the query is submitted. */}
  function submit(event:FormEvent){event.preventDefault();try{const result=compileScreenQuery(text,us);setError('');onRun(result);}catch(e){setError(e instanceof Error?e.message:'Check the query.');}}
  return <form onSubmit={submit} className="surface screener-query-box" aria-label="Query screener">
    <label className="field"><strong>Type your screen</strong>
      <textarea value={text} maxLength={1000} rows={2} aria-describedby="query-syntax" onChange={e=>{setText(e.target.value);setError('');}} placeholder={example}/></label>
    <p id="query-syntax" className="subtle">Use EMA9 &gt; EMA21 for stocks already above. Add “crossed today” for new crossovers only. Queries replace the current filter selection.</p>
    <div className="query-examples">{[example,`${us?'SP500':'Nifty500'} EMA9 < EMA21 crossed today`,`${us?'SP500':'Nifty500'} EMA9 > EMA21 and RSI >= 60`].map(value=><Button type="button" variant="ghost" key={value} onClick={()=>{setText(value);setError('');}}>{value}</Button>)}</div>
    {preview&&<div className="query-preview"><strong>{preview.explanation}</strong><p>{preview.formula}</p></div>}
    <Button type="submit">Run query</Button>
    {error&&<p role="alert">{error}</p>}
  </form>;
}
