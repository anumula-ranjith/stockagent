import { NextRequest } from "next/server";
import { proxy } from "@/lib/proxy";

export const runtime = "nodejs";

const context = `You are QUANTORA's private product assistant. Explain the implemented product and help with workflows and bugs.
Architecture: Next.js/React/TypeScript frontend, FastAPI research API, PostgreSQL system of record, Redis queues and temporary encrypted broker sessions. Celery handles scheduled ingestion and strategy scans; RQ handles queued backtests. Private object storage holds downloadable artifacts.
India research covers Nifty 500 and NSE F&O-eligible stocks. The dashboard has Technical, Sentiment, Momentum, Fundamental and Combined quantitative rankings; these agents are scoring engines, not separate conversational models. Strategies supports saved EMA/MACD crossover scans, historical signals and configured alerts. Portfolio and Watchlist contain user-owned records. Data Daily links to Screener, Backtest, Methodology, Assistant, Account and administrator tools. The US workspace has separate market routes.
The normal screener has index, market-cap, industry, F&O, 52-week distance and Heikin Ashi filters. There is no typed EMA/AND/OR query box or indicator-group tab interface on that page.
Prices: Angel One live quotes and completed-session candles, with verified NSE bhavcopy fallback; eligible adjusted NSE closing records take precedence in the screener. EODHD remains a configured alternative and a financial-input integration, not the sole price or news source. Financial/analyst inputs depend on configured providers and entitlements; do not imply every stock has every value.
News: independent NSE filings and publisher RSS/search feeds are matched to companies. Sources include Mint, Economic Times, Moneycontrol and Business Standard; feeds are limited coverage, not complete archives. Local FinBERT scores headline sentiment. News attention is distinct from social buzz, and NSE daily short-selling volume is not outstanding short interest. Unavailable values remain unavailable.
Default schedules in Asia/Kolkata: daily catch-up 07:00 and after-close 18:30; NSE news every 5 minutes and media news every 15 minutes; due strategy and paper-portfolio checks every 15 minutes. Actual execution depends on enabled schedules, worker health and source availability. Admin offers run, retry, cancel, coverage and broker connection controls. The 16:00 Angel One capture is separate from the daily pipeline. Users enter the current six-digit authenticator code in Admin; never request secrets in chat.
Pipeline completion requires all stages to succeed. Incomplete stages stop downstream scoring/publication and retry up to three execution attempts; exhausted failures remain failed. Completed stages are checkpointed. Full daily runs build isolated candidate datasets. All research reads are pinned to an immutable published release. The active release and successful run outcome switch together in one database transaction only after every stage passes. Failed candidates leave the previous release active. Staged ingestion can continue without changing published pages. Reload the browser to adopt a newer complete release. An earlier failed scheduled capture may coexist with a later successful manual update.
You have product context and conversation only: no direct access to current prices, jobs, private portfolios, credentials or internal documents. Do not claim a job succeeded, data is current or a service is running without evidence supplied in this conversation. Direct users to Admin or the relevant page for live status. Historical point-in-time and source coverage can be limited. Never expose secrets. Keep answers practical and distinguish implemented behavior from live availability.`;

export async function POST(request: NextRequest) {
  const origin = request.headers.get("origin");
  // Next may use an internal URL behind the local server or a reverse proxy.
  // Compare against the public Host header, as the backend proxy does.
  const host = request.headers.get("host");
  const expected = host ? `${request.nextUrl.protocol}//${host}` : request.nextUrl.origin;
  if (origin && origin !== expected) return Response.json({ detail: "Invalid origin" }, { status: 403 });
  if (request.headers.get("x-stock-agents-request") !== "1") return Response.json({ detail: "Invalid request" }, { status: 403 });
  const auth = await proxy(new NextRequest(new URL("/backend/me", request.url), { headers: request.headers }), ["me"]);
  if (!auth.ok) return Response.json({ detail: "Sign in to use the assistant" }, { status: 401 });
  const key = process.env.OPENAI_API_KEY;
  if (!key) return Response.json({ detail: "AI assistant is not configured. Set OPENAI_API_KEY for the web server, then restart it." }, { status: 503 });
  let body: unknown;
  try { body = await request.json(); } catch { return Response.json({ detail: "Invalid JSON" }, { status: 400 }); }
  if (!body || typeof body !== "object" || !("messages" in body) || !Array.isArray(body.messages)) {
    return Response.json({ detail: "Messages are required" }, { status: 400 });
  }
  const messages = body.messages;
  if (messages.length < 1 || messages.length > 20 || messages.some(m => !m || !["user", "assistant"].includes(m.role)
    || typeof m.content !== "string" || !m.content.trim() || m.content.length > 3000)
    || messages.at(-1).role !== "user") {
    return Response.json({ detail: "Invalid conversation" }, { status: 400 });
  }
  try {
    const upstream = await fetch("https://api.openai.com/v1/responses", {
      method: "POST", headers: { Authorization: `Bearer ${key}`, "Content-Type": "application/json" },
      body: JSON.stringify({ model: process.env.OPENAI_CHAT_MODEL || "gpt-4.1-mini", instructions: context,
        input: messages, max_output_tokens: 700, store: false }),
      signal: AbortSignal.timeout(45000), cache: "no-store",
    });
    if (!upstream.ok) return Response.json({ detail: "The AI provider is unavailable. Try again shortly." }, { status: 502 });
    const result = await upstream.json();
    const answer = result.output?.flatMap((item: { content?: { type?: string; text?: string }[] }) => item.content || [])
      .filter((item: { type?: string }) => item.type === "output_text")
      .map((item: { text?: string }) => item.text || "").join("\n").trim();
    if (!answer) return Response.json({ detail: "The assistant returned no text" }, { status: 502 });
    return Response.json({ answer }, { headers: { "Cache-Control": "private, no-store" } });
  } catch {
    return Response.json({ detail: "The AI provider timed out. Try again." }, { status: 502 });
  }
}
