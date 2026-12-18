import type { components } from "./api-types";

type Schemas = components["schemas"];
export type User = Schemas["UserOut"];
export type Health = Schemas["HealthOut"];
export type UniverseRow = Schemas["UniverseRow"];
export type NSEListing = UniverseRow & {official_close?: number | null; live_price?: number | null; live_time?: string | null; series?: string | null; last_trade?: string | null; technical_only?: boolean};
export type PriceBar = Schemas["PriceBar"];
export type NewsItem = Schemas["NewsItem"];
export type ScoreRow = Schemas["AgentScoreRow"];
export type HistoryPoint = Schemas["AgentHistoryPoint"];
export type Combine = Schemas["CombineOut"];
export type RankedStock = Schemas["CombineRow"];
export type JobRef = Schemas["BacktestJobRef"];
export type JobStatus = Schemas["JobStatusOut"];
export type LoginBody = Schemas["LoginRequest"];

export const agents = ["technical", "sentiment", "momentum", "fundamental"] as const;
export type Agent = typeof agents[number];
export const agentLabels: Record<Agent, string> = {
  technical: "Technical", sentiment: "Sentiment", momentum: "Momentum", fundamental: "Fundamental",
};

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

function validationDetails(detail: unknown): string | undefined {
  if (typeof detail === "string") return detail;
  if (!Array.isArray(detail)) return;
  const messages = detail.flatMap(issue => {
    if (!issue || typeof issue.msg !== "string") return [];
    const path = Array.isArray(issue.loc) ? issue.loc.filter((part: unknown) =>
      part !== "body" && part !== "query" && part !== "path") : [];
    const field = path.join(" / ").replace(/_/g, " ").replace(/pct/g, "(%)");
    const message = issue.type === "extra_forbidden"
      ? "This option is unsupported by the running API."
      : issue.msg.replace(/^Value error, /, "");
    return [field ? field + ": " + message : message];
  });
  return [...new Set(messages)].join(". ") || undefined;
}

// All research requests share one pin until the server publishes another complete release.
let publication: Promise<string | undefined> | undefined;
let recoveringPublication = false;

async function latestMarketRelease(signal?: AbortSignal): Promise<string | undefined> {
  const base = (process.env.NEXT_PUBLIC_API_BASE || "/backend").replace(/\/$/, "");
  const response = await fetch(base + "/market-release", {credentials: "same-origin", cache: "no-store", signal});
  if (!response.ok) throw new ApiError(response.status, "Unable to verify the published market dataset.");
  const data = await response.json();
  if (data.enabled === false) return undefined;
  const version = data.release?.schema_name;
  if (data.enabled !== true || typeof version !== "string" || !version.trim())
    throw new ApiError(503, "Waiting for a complete published market dataset.");
  return version;
}

export async function pinnedMarketRelease(): Promise<string | undefined> {
  if (typeof window === "undefined") return undefined;
  publication ??= latestMarketRelease().catch(error => {
    publication = undefined;
    recoveringPublication = true;
    throw error;
  });
  return publication;
}

export async function refreshMarketRelease(signal: AbortSignal): Promise<boolean> {
  const hadPin = !!publication;
  const previous = await pinnedMarketRelease();
  const latest = hadPin ? await latestMarketRelease(signal) : previous;
  if (signal.aborted || (previous && !latest)) return false;
  const changed = previous !== latest || recoveringPublication;
  if (changed) publication = Promise.resolve(latest);
  recoveringPublication = false;
  return changed;
}

export async function apiResponse(path: string, init: RequestInit = {}): Promise<Response> {
  const headers = new Headers(init.headers);
  if(!/^\/(company-news|screener\/(?:market-status|technical-coverage)|me|admin|login|logout|signup|register|account|health|market-release|forgot-password|reset-password|verify-email|resend-verification|change-password)(\/|$)/.test(path.split('?')[0])){
    const release=await pinnedMarketRelease();
    if(release)headers.set('X-Market-Release',release);
  }
  if (init.method && !["GET", "HEAD"].includes(init.method.toUpperCase())) headers.set("X-Stock-Agents-Request", "1");
  if (typeof init.body === "string") headers.set("Content-Type", "application/json");
  const base = (process.env.NEXT_PUBLIC_API_BASE || "/backend").replace(/\/$/, "");
  const response = await fetch(base + path, {
    ...init, headers, credentials: "same-origin", cache: "no-store",
  });
  if (!response.ok) {
    const data = await response.json().catch(() => null);
    const detail = validationDetails(data?.detail);
    throw new ApiError(response.status, response.status === 429
      ? "Rate limit reached. Try again later."
      : detail || (response.status === 422 ? "Check the inputs and try again." : `The server returned HTTP ${response.status}. Try again or report this status if it persists.`));
  }
  const pinned=headers.get('X-Market-Release');
  if(pinned && response.headers.get('X-Market-Release')!==pinned){
    throw new ApiError(503,'The response does not match this published market version. Refresh the page.');
  }
  return response;
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await apiResponse(path, init);
  return (response.status === 204 ? undefined : await response.json()) as T;
}
