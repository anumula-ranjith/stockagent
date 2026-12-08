import { queryOptions } from "@tanstack/react-query";
import { api } from "./api";
import type { ProvisionalScreenResult } from "./provisional-prices";
import { defaultScreen, screenRequest } from "./screen-filters";

export function screenQuery(user: string, filters = defaultScreen, us = false) {
  return queryOptions({
    queryKey: [us ? "sp500-screen" : "nifty-screen", user, filters],
    refetchInterval: us ? false : 60_000,
    queryFn: async ({signal}) => ({...await api<ProvisionalScreenResult>(us ? "/us/screener/run" : "/screener/run", {
      method: "POST", signal, body: JSON.stringify(screenRequest(filters)),
    }), filters}),
  });
}
