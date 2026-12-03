import { z } from "zod";

export function validDistance(value: string) {
  return value === "" || (/^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$/.test(value)
    && Number(value) >= -100 && Number(value) <= 10000);
}

const screenSchema = z.object({
  session_scope: z.enum(['latest','today']).default('latest'),
  index_code: z.string().regex(/^(?:NIFTY[A-Z0-9]{1,30}|SP500)$/),
  cap: z.enum(["", "large", "mid", "small"]),
  industry: z.string().max(150),
  fo_only: z.boolean(),
  reference: z.enum(["high", "low"]),
  distance: z.string().max(40).refine(validDistance),
  heikin_ashi_rule: z.enum(["any", "green_to_red", "red_to_green"]),
  ema_fast: z.number().int().min(1).max(199).default(9),
  ema_slow: z.number().int().min(2).max(200).default(21),
  ema_rule: z.enum(['any','above','below','cross_up','cross_down']).default('any'),
  ema_sessions_ago: z.number().int().min(0).max(20).default(0),
  macd_fast: z.number().int().min(1).max(199).default(12),
  macd_slow: z.number().int().min(2).max(200).default(26),
  macd_signal: z.number().int().min(1).max(100).default(9),
  macd_rule: z.enum(['any','above','below','cross_up','cross_down']).default('any'),
  macd_sessions_ago: z.number().int().min(0).max(20).default(0),
  sma_period: z.number().int().min(2).max(200).default(20),
  rsi_period: z.number().int().min(2).max(100).default(14),
  atr_period: z.number().int().min(2).max(100).default(14),
  adx_period: z.number().int().min(2).max(100).default(14),
  bb_period: z.number().int().min(2).max(200).default(20),
  bb_std: z.number().min(.1).max(5).default(2),
  stoch_period: z.number().int().min(2).max(100).default(14),
  stoch_smooth: z.number().int().min(1).max(20).default(3),
  roc_period: z.number().int().min(1).max(200).default(12),
  volume_period: z.number().int().min(2).max(200).default(20),
  technical_mode: z.enum(['all','any']).default('all'),
  technical_rules: z.array(z.object({metric:z.string().min(1).max(40),operator:z.enum(['at_least','at_most']),value:z.number().min(-1e15).max(1e15)})).max(12).default([]),
});
export type ScreenFilters = z.infer<typeof screenSchema>;
export const defaultScreen: ScreenFilters = screenSchema.parse({
  index_code: "NIFTY500", cap: "", industry: "", fo_only: false,
  reference: "high", distance: "", heikin_ashi_rule: "any",
});

export function parseScreen(raw?: string | null): ScreenFilters | undefined {
  if (!raw || raw.length > 8000) return;
  try {
    return screenSchema.safeParse(JSON.parse(raw)).data;
  } catch { return; }
}

export const screenStorageKey = (user: string, us = false) => (us ? "sp500-screener:v1:" : "nifty-screener:v1:") + user;
export const marketDefaults = (us: boolean) => us ? {...defaultScreen, index_code:"SP500"} : defaultScreen;
export function savedScreen(user: string, us = false) {
  try {
    const saved = parseScreen(window.localStorage.getItem(screenStorageKey(user, us)));
    if (saved && (saved.index_code === "SP500") === us) return saved;
  } catch { /* Browser storage may be unavailable. */ }
  return marketDefaults(us);
}

export function screenRequest(screen: ScreenFilters) {
  const {reference, distance, cap, industry, ...filters} = screen;
  const pct = Number(distance);
  const range = distance === "" ? {} : {[(pct < 0 ? "below_" : "above_") + reference + "_pct"]: Math.abs(pct)};
  return {...filters, ...range, cap: cap || null, industry: industry || null};
}

export const candleLabels = {
  any: "Any candle", green_to_red: "Green → Red", red_to_green: "Red → Green",
};

export function screenDescription(screen: ScreenFilters) {
  const pct = Number(screen.distance);
  const level = "52-week " + screen.reference;
  const range = screen.distance === "" ? "Any 52-week distance" : pct === 0 ? "At the " + level
    : `Within ${Math.abs(pct)}% ${pct < 0 ? "below" : "above"} the ${level}`;
  return [screen.index_code, screen.cap ? screen.cap + " cap" : "All sizes",
    screen.session_scope==='today'?'Today only':'Latest available session',
    screen.industry || "All industries", screen.fo_only ? "F&O eligible only" : "All F&O statuses",
    range, "Heikin Ashi · " + candleLabels[screen.heikin_ashi_rule],
    `EMA ${screen.ema_fast}/${screen.ema_slow}: ${screen.ema_rule}; MACD ${screen.macd_fast}/${screen.macd_slow}/${screen.macd_signal}: ${screen.macd_rule}`,
    ...screen.technical_rules.map(r=>`${r.metric} ${r.operator==='at_least'?'≥':'≤'} ${r.value}`),
    screen.technical_rules.length ? `Match ${screen.technical_mode} technical conditions` : 'No numeric technical conditions'].join(" · ");
}

export function intradayLabel(result: {price_source?: string | null; exchange_trade_at?: string | null}) {
  if (result.price_source === "mixed") return "Mixed price sources";
  if (result.price_source !== "angel_one") return null;
  const date = result.exchange_trade_at ? new Date(result.exchange_trade_at) : null;
  if (!date || !Number.isFinite(date.valueOf())) return "Angel One · intraday";
  const time = date.toLocaleTimeString("en-IN", {timeZone: "Asia/Kolkata", hour: "numeric", minute: "2-digit", hour12: true});
  return `Angel One · ${time} IST · intraday`;
}
