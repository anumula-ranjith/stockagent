import type { components } from "./api-types";

export type ProvisionalPublication = {
  revision: string;
  trade_date: string;
  captured_at: string;
};
export type ProvisionalQuote = ProvisionalPublication & {
  open?: number;
  high?: number;
  low?: number;
  price: number;
  volume: number;
  time: string;
  provisional: true;
};
export type ProvisionalScreenRow = components["schemas"]["ScreenRow"] & {
  latest_price?: number | null;
  latest_volume?: number | null;
  latest_trade_at?: string | null;
  price_provisional?: boolean;
};
export type ProvisionalScreenResult = Omit<components["schemas"]["ScreenResult"], "rows"> & {
  provisional?: ProvisionalPublication | null;
  rows: ProvisionalScreenRow[];
};

export function indiaDay(now = new Date()): string {
  return new Intl.DateTimeFormat("en-CA", {timeZone: "Asia/Kolkata"}).format(now);
}

export function quoteTime(value: string): string {
  return new Intl.DateTimeFormat("en-IN", {dateStyle: "medium", timeStyle: "medium", timeZone: "Asia/Kolkata"}).format(new Date(value)) + " IST";
}
