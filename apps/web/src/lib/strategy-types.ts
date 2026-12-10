import { defaultScreen, parseScreen, screenRequest, type ScreenFilters } from "./screen-filters";
import type { Indicator } from "@/components/technical-screen-fields";

export type Direction = "buy"|"sell";
export type Signal = Direction|"extreme_buy"|"extreme_sell";
export const histogramStrategyNames = {buy: "Crossover Buy + Histogram", sell: "Crossover Sell + Histogram"} as const;
export const signalLabel=(signal:string)=>signal.split("_").map(word=>word.charAt(0).toUpperCase()+word.slice(1)).join(" ");
export type StrategyConfig = {direction?:Direction;screen: ReturnType<typeof screenRequest>; ema_lookback:number; macd_lookback:number; combined_lookback:number; require_above:boolean;signal_mode:"either"|"both_with_today"|"custom_screen";top_combined:number|null;min_histogram_pct?:number};
export type StrategyInput = {name:string; config:StrategyConfig; enabled:boolean; email_enabled:boolean; email_recipient:string|null; run_hour:number; run_minute:number; portfolio_id:string|null; portfolio_signal:"buy"|"extreme_buy"};
export type Strategy = StrategyInput & {is_custom?:boolean;can_edit:boolean;id:string; revision:string; asof:string|null; matches:number|null; emailed_at:string|null; email_error:string|null; daily_email_recipients?:string[]|null};
export type RankedStock = {ticker:string;company_name?:string|null;combined_score:number;combined_rank:number;ema_crossover_date?:string|null;macd_crossover_date?:string|null;crossed_today?:string[]};
export type SignalRow = {technical?:Record<string,number|null>;histogram?:number;histogram_previous?:number;rsi?:number;previous_rsi?:number;rsi_average?:number;histogram_pct?:number;ticker:string; company_name?:string|null; industry:string|null; cap:string|null; close:number; signal:Signal; ema_buy?:boolean; macd_buy?:boolean; ema_sell?:boolean; macd_sell?:boolean; ema_crossover_date:string|null; macd_crossover_date:string|null; ema_dates:string[]; macd_dates:string[]; ema_fast:number|null; ema_slow:number|null; macd:number|null; macd_signal:number|null;combined_score?:number;combined_rank?:number;crossed_today?:string[]};
export type StrategyResult = {captured_at?:string;quote_warning?:string;min_histogram_pct?:number;provisional?:boolean;direction?:Direction;condition_metrics?:string[];signal_mode?:"histogram_turn"|"rsi_recovery"|"rsi_crossover"|"custom_screen";asof:string|null; members:number; priced:number; rows:SignalRow[]; technical_catalog:Indicator[]; index_options:Record<string,string>; industries:string[];ranked_universe?:RankedStock[];ranking_asof?:string;ranking_requested?:number;ranking_available?:number};
export type StrategyBatch = {revision:string; asof:string; result:StrategyResult; emailed_at:string|null; email_error:string|null; saved_at:string};
export type StrategyHistory = {revision:string; asof:string; matches:number; emailed_at:string|null; email_error:string|null; saved_at:string};
export type Candidate = {strategy_id:string; revision:string; strategy_name:string; asof:string; ticker:string; signal:Signal; current:boolean; details:SignalRow & {added_by_user?:boolean}};
export type StrategyDraft = Omit<StrategyInput,"config"> & {direction:Direction;screen:ScreenFilters; ema_lookback:number; macd_lookback:number; combined_lookback:number; require_above:boolean;signal_mode:"either"|"both_with_today"|"custom_screen";top_combined:number|null;min_histogram_pct?:number};

export function newStrategy():StrategyDraft {
  return {direction:"buy",name:"Crossover Buy Signal", screen:{...defaultScreen}, ema_lookback:3, macd_lookback:4, combined_lookback:3,
    require_above:true,signal_mode:"either",top_combined:null, enabled:true, email_enabled:false, email_recipient:null, run_hour:19, run_minute:0, portfolio_id:null, portfolio_signal:"extreme_buy"};
}
export function rankedCrossoverStrategy(name:"Rule1"|"CrossoverMath"):StrategyDraft {
  return {...newStrategy(),name,screen:{...defaultScreen,index_code:"NIFTY100"},
    top_combined:30,signal_mode:"both_with_today",ema_lookback:3,macd_lookback:4};
}
export function strategyBody(draft:StrategyDraft):StrategyInput {
  const {direction,screen,ema_lookback,macd_lookback,combined_lookback,require_above,signal_mode,top_combined,min_histogram_pct,...settings}=draft;
  return {...settings,email_recipient:settings.email_recipient?.trim()||null,config:{direction,screen:screenRequest(screen),ema_lookback,macd_lookback,combined_lookback,require_above,signal_mode,top_combined,min_histogram_pct}};
}
export function strategyDraft(row:Strategy):StrategyDraft {
  const {config,name,enabled,email_enabled,email_recipient,run_hour,run_minute,portfolio_id,portfolio_signal}=row;
  const screen=config.screen;
  let reference:"high"|"low"="high", distance="";
  for (const [key,sign,ref] of [["below_high_pct",-1,"high"],["above_high_pct",1,"high"],["below_low_pct",-1,"low"],["above_low_pct",1,"low"]] as const) {
    const value=(screen as Record<string,unknown>)[key];
    if(typeof value==='number'){reference=ref;distance=String(value*sign);break;}
  }
  const parsed=parseScreen(JSON.stringify({...defaultScreen,...screen,cap:screen.cap??"",industry:screen.industry??"",reference,distance}))??{...defaultScreen};
  return {direction:config.direction??"buy",name,enabled,email_enabled,email_recipient:email_recipient??null,run_hour,run_minute,portfolio_id,portfolio_signal,
    ema_lookback:config.ema_lookback,macd_lookback:config.macd_lookback,combined_lookback:config.combined_lookback,
    require_above:config.require_above,signal_mode:config.signal_mode??"either",top_combined:config.top_combined??null,min_histogram_pct:config.min_histogram_pct??undefined,screen:parsed};
}
