import { queryOptions } from "@tanstack/react-query";
import { api } from "./api";
import type { ProvisionalScreenResult } from "./provisional-prices";
import { defaultScreen, screenRequest } from "./screen-filters";

export function screenQuery(user: string, filters = defaultScreen) {
  return queryOptions({
    queryKey: ["nifty-screen", user, filters],
    refetchInterval: 60_000,
    queryFn: async ({signal}) => ({...await api<ProvisionalScreenResult>("/screener/run", {
      method: "POST", signal, body: JSON.stringify(screenRequest(filters)),
    }), filters}),
  });
}
