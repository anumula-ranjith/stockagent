import { marketDefaults, type ScreenFilters } from './screen-filters';
export type CompiledScreen = {filters:ScreenFilters; explanation:string; formula:string};
/** A bounded query language, not JavaScript/SQL evaluation or an LLM guess. */
export function compileScreenQuery(input:string, us=false):CompiledScreen {
  if(!input.trim() || input.length>1000) throw new Error('Enter a query of up to 1,000 characters.');
  let text=input.toLowerCase().replace(/\.(?=\s*$)/,'').replace(/[;,:?]/g,' ').replace(/\bema\s*\(\s*(\d+)\s*\)/g,'ema$1');
  const filters={...marketDefaults(us),technical_rules:[]} as ScreenFilters;
  const universes=[...text.matchAll(/\b(nifty\s*(?:500|200|100|50)|s\s*&\s*p\s*500|sp500)\b/g)];
  if(universes.length>1) throw new Error('Choose one stock universe per query.');
  if(universes.length){
    const index=universes[0][0].replace(/\s+/g,'').replace('s&p','sp').toUpperCase();
    if((index==='SP500')!==us) throw new Error('Switch the stock market before querying this universe.');
    filters.index_code=index;text=text.replace(universes[0][0],' ');
  }
  const today=/\btoday\b/.test(text);
  filters.session_scope=today?'today':'latest';
  text=text.replace(/\btoday\b/g,' ').replace(/\blatest\s+(?:trading\s+)?session\b/g,' ');
  if(/\bf\s*&\s*o\b/.test(text)){filters.fo_only=true;text=text.replace(/\bf\s*&\s*o\b/g,' ');}
  const crossed=/\bcross(?:ed|es|ing)?\b/.test(text);
  text=text.replace(/\bcross(?:ed|es|ing)?\s+(above|over|up)\b/g,' > ')
    .replace(/\bcross(?:ed|es|ing)?\s+(below|under|down)\b/g,' < ')
    .replace(/\b(is\s+)?above\b/g,' > ').replace(/\b(is\s+)?below\b/g,' < ')
    .replace(/\bcross(?:ed|es|ing)?\b/g,' ');
  const ema=[...text.matchAll(/\bema\s*(\d+)\s*([<>])\s*ema\s*(\d+)\b/g)];
  if(ema.length!==1) throw new Error('Use one EMA comparison, for example: Nifty500 EMA9 crossed above EMA21 today.');
  const [expression,a,op,b]=ema[0];const fast=Number(a),slow=Number(b);
  if(fast<1||slow>200||fast>=slow) throw new Error('Use a fast EMA from 1–199 and a longer slow EMA up to 200.');
  filters.ema_fast=fast;filters.ema_slow=slow;
  filters.ema_rule=crossed?(op==='>'?'cross_up':'cross_down'):(op==='>'?'above':'below');
  filters.ema_sessions_ago=0;
  text=text.replace(expression,' ');
  const extras=[...text.matchAll(/\b(rsi|adx|roc|atr_pct|volume_ratio)\s*(>=|<=|≥|≤)\s*(-?\d+(?:\.\d+)?)\b/g)];
  filters.technical_rules=extras.map(m=>({metric:m[1],operator:m[2]==='>='||m[2]==='≥'?'at_least':'at_most',value:Number(m[3])}));
  if(extras.length>12||extras.some(m=>Math.abs(Number(m[3]))>1e15)) throw new Error('Use at most 12 finite numeric conditions.');
  for(const extra of extras) text=text.replace(extra[0],' ');
  text=text.replace(/\b(show|me|the|only|stocks|stock|tickers|ticker|that|which|have|has|in|from|where|and|with|eligible|please|i|need|is|it)\b/g,' ').trim();
  if(text) throw new Error(`Could not understand “${text.replace(/\s+/g,' ')}”. Use EMA comparisons, crossed above/below, today, and optional RSI/ADX/ROC/ATR_pct/volume_ratio >= or <= conditions joined with AND.`);
  const reverse=op==='>'?'≤':'≥';
  const formula=crossed?`Previous session: EMA${fast} ${reverse} EMA${slow}; selected session: EMA${fast} ${op} EMA${slow}.`:`Selected session: EMA${fast} ${op} EMA${slow}. This does not require a new crossover.`;
  return {filters,formula,explanation:`${filters.index_code} · ${crossed?'New crossover':'EMA relationship'} · ${today?'Today only':'Latest available session'}${filters.fo_only?' · F&O eligible only':''}${extras.length?` · ${extras.length} additional AND condition(s)`:''}`};
}
