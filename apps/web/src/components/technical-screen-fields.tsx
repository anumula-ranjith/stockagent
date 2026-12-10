"use client";
import { RsiGuide } from "@/components/rsi-guide";
import type { ScreenFilters } from '@/lib/screen-filters';
import { Button } from '@/components/ui/button';

export type Indicator = {key:string;label:string;group:string;unit:string};
type Props = {screen:ScreenFilters;change:(patch:Partial<ScreenFilters>)=>void;catalog:Indicator[]};
const relationships = {any:'Any relationship',above:'Above',below:'Below',cross_up:'Bullish crossover',cross_down:'Bearish crossover'};

export function TechnicalScreenFields({screen,change,catalog}:Props) {
  const period=(key:keyof ScreenFilters,label:string,min:number,max:number,step=1)=><label className="field" key={key}>{label}
    <input type="number" required min={min} max={max} step={step} value={Number.isFinite(Number(screen[key])) ? Number(screen[key]) : ""}
      onChange={e=>change({[key]:e.target.valueAsNumber})}/></label>;
  return <>
    <fieldset><legend>Technical conditions</legend>
      <p className="subtle">Add up to 12 conditions. Unavailable values never pass a condition. Units are shown beside each indicator.</p>
      <label className="field">Match conditions<select value={screen.technical_mode} onChange={e=>change({technical_mode:e.target.value as 'all'|'any'})}>
        <option value="all">All conditions (AND)</option><option value="any">Any condition (OR)</option></select></label>
      {screen.technical_rules.map((rule,index)=><div key={index} className="technical-condition">
        <label className="field">Indicator {index+1}<select value={rule.metric} onChange={e=>change({technical_rules:screen.technical_rules.map((r,i)=>i===index?{...r,metric:e.target.value}:r)})}>
          {catalog.map(item=><option key={item.key} value={item.key}>{item.label} · {item.unit}</option>)}</select></label>
        <label className="field">Comparison<select value={rule.operator} onChange={e=>change({technical_rules:screen.technical_rules.map((r,i)=>i===index?{...r,operator:e.target.value as 'at_least'|'at_most'}:r)})}>
          <option value="at_least">At least (≥)</option><option value="at_most">At most (≤)</option></select></label>
        <label className="field">Threshold<input type="number" required step="any" min={-1e15} max={1e15} value={Number.isFinite(rule.value) ? rule.value : ""}
          onChange={e=>change({technical_rules:screen.technical_rules.map((r,i)=>i===index?{...r,value:e.target.valueAsNumber}:r)})}/></label>
        <Button type="button" variant="ghost" onClick={()=>change({technical_rules:screen.technical_rules.filter((_,i)=>i!==index)})}>Remove condition {index+1}</Button>
      </div>)}
      {screen.technical_rules.some(rule => rule.metric === "rsi") && <RsiGuide/>}
      <Button type="button" disabled={!catalog.length||screen.technical_rules.length>=12} onClick={()=>change({technical_rules:[...screen.technical_rules,{metric:'rsi',operator:'at_least',value:50}]})}>Add indicator condition</Button>
    </fieldset>
    <fieldset><legend>EMA and MACD</legend>
      <details><summary>Periods and crossover filters</summary>
        {period('ema_fast','Fast EMA',1,199)}{period('ema_slow','Slow EMA',2,200)}
        <label className="field">Fast EMA versus slow EMA<select value={screen.ema_rule} onChange={e=>change({ema_rule:e.target.value as ScreenFilters['ema_rule']})}>{Object.entries(relationships).map(([v,l])=><option key={v} value={v}>{l}</option>)}</select></label>
        {period('ema_sessions_ago','EMA trading sessions ago',0,20)}
        {period('macd_fast','MACD fast',1,199)}{period('macd_slow','MACD slow',2,200)}{period('macd_signal','MACD signal',1,100)}
        <label className="field">MACD versus signal<select value={screen.macd_rule} onChange={e=>change({macd_rule:e.target.value as ScreenFilters['macd_rule']})}>{Object.entries(relationships).map(([v,l])=><option key={v} value={v}>{l}</option>)}</select></label>
        {period('macd_sessions_ago','MACD trading sessions ago',0,20)}
      </details>
    </fieldset>
    <fieldset><legend>Indicator settings</legend><details><summary>Customize lookback periods</summary>
      {period('sma_period','SMA sessions',2,200)}{period('rsi_period','RSI sessions',2,100)}
      {period('atr_period','ATR sessions',2,100)}{period('adx_period','ADX sessions',2,100)}
      {period('bb_period','Bollinger sessions',2,200)}{period('bb_std','Bollinger standard deviations',.1,5,.1)}
      {period('stoch_period','Stochastic / Williams sessions',2,100)}{period('stoch_smooth','Stochastic %D smoothing',1,20)}
      {period('roc_period','Rate-of-change sessions',1,200)}{period('volume_period','Volume average sessions',2,200)}
    </details></fieldset>
  </>;
}
