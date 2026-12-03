"""Screen the latest locally stored S&P 500 membership and adjusted US daily bars."""
from datetime import date, timedelta

import numpy as np
import pandas as pd
from fastapi import HTTPException
from pydantic import model_validator

from stock_agents.api.screener import History, Screen, evaluate
from stock_agents.common.config import load_settings
from stock_agents.common.snapshot_cache import SnapshotCache
from stock_agents.sources.eodhd import EODHDClient
from stock_agents.storage.warehouse import connect


class USScreen(Screen):
    index_code: str = "SP500"

    @model_validator(mode="after")
    def known_index(self):
        if self.index_code != "SP500":
            raise ValueError("Unknown S&P 500 universe")
        return self


_history = SnapshotCache(ttl=300, max_age=1800, capacity=1)
_metadata = SnapshotCache(ttl=21600, max_age=86400, capacity=2)
FIELDS = ["date", "ticker", "open", "high", "low", "close", "adj_close", "volume"]


def history():
    with connect(read_only=True) as db:
        components = db.execute("SELECT components FROM us_market.sp500_membership_snapshot ORDER BY as_of DESC LIMIT 1").scalar()
        if not components:
            raise HTTPException(503, "S&P 500 membership is unavailable")
        members = pd.Index(sorted(components), name="ticker")
        rows = db.execute("""SELECT date,ticker,open,high,low,close,adj_close,volume FROM us_market.prices_daily
            WHERE source='eodhd' AND ticker=ANY(?) AND date>=? AND volume>0 ORDER BY date""",
            [members.tolist(), date.today()-timedelta(days=1100)]).all()
    if not rows:
        raise HTTPException(503, "S&P 500 daily history is unavailable")
    frames = [pd.DataFrame(rows, columns=FIELDS)]
    last = str(frames[0].date.max())
    for path in sorted((load_settings().paths.raw_dir / "us").glob("us-eod-????-??-??.csv")):
        day = path.stem[-10:]
        if day <= last or day > date.today().isoformat():
            continue
        bars = pd.read_csv(path).rename(columns={"adjusted_close":"adj_close"})
        frames.append(bars.loc[bars.ticker.isin(members) & bars.date.eq(day) &
                               bars.source.eq("eodhd") & bars.volume.gt(0), FIELDS])
    data = pd.concat(frames, ignore_index=True)
    data["date"] = pd.to_datetime(data.date)
    def wide(key):
        return data.pivot(index="date",columns="ticker",values=key).reindex(columns=members).astype(float).where(lambda x: x.gt(0) & np.isfinite(x))
    raw, adjusted = wide("close"), wide("adj_close")
    factor = adjusted / raw
    return History(members, adjusted, wide("high")*factor, wide("low")*factor, raw,
                   industries={t:m["Industry"] for t,m in components.items() if m.get("Industry")},
                   open=wide("open")*factor, latest_sources={t:"eodhd" for t in members}, volume=wide('volume'))


def cap_groups():
    groups = {k:set() for k in ("large","mid","small")}
    for row in EODHDClient.from_env().bulk_eod("US"):
        cap = pd.to_numeric(row.get("MarketCapitalization"), errors="coerce")
        if pd.notna(cap) and cap > 0:
            groups["large" if cap >= 10e9 else "mid" if cap >= 2e9 else "small"].add(row["code"])
    if not any(groups.values()):
        raise ValueError("Missing capitalization data")
    return groups


def optionable():
    from stock_agents.api.us_market import alpaca
    import os
    host = "https://paper-api.alpaca.markets" if os.getenv("ALPACA_PAPER","true").lower() != "false" else "https://api.alpaca.markets"
    assets = alpaca("/v2/assets", {"asset_class":"us_equity","status":"active","attributes":"options_enabled"}, host)
    return {a["symbol"].replace(".","-") for a in assets if "has_options" in a.get("attributes",[])}


def run(query):
    from dataclasses import replace
    from hashlib import sha256
    import json
    h = _history.get("prices", history)
    try:
        groups = dict(_metadata.get("caps", cap_groups))
    except Exception:
        if query.cap:
            raise HTTPException(503, "US market-cap classifications are unavailable") from None
        groups = {}
    if query.fo_only:
        try:
            groups["US_OPTIONS"] = _metadata.get("options", optionable)
        except Exception:
            raise HTTPException(503, "US options eligibility is unavailable") from None
    result = evaluate(replace(h,groups=groups), query, us=True)
    result["export_version"] = sha256(json.dumps(result["rows"],sort_keys=True).encode()).hexdigest()
    return result
