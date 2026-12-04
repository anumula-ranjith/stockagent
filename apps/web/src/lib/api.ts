import type { components } from "./api-types";

type Schemas = components["schemas"];
export type User = Schemas["UserOut"];
export type Health = Schemas["HealthOut"];
export type UniverseRow = Schemas["UniverseRow"];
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

export async function apiResponse(path: string, init: RequestInit = {}): Promise<Response> {
  const headers = new Headers(init.headers);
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
  return response;
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await apiResponse(path, init);
  return (response.status === 204 ? undefined : await response.json()) as T;
}
