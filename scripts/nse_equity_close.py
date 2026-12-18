"""Reconcile a frozen NSE equity directory against a completed session's final archive."""
import argparse
import csv
import io
import sqlite3
import zipfile
from contextlib import closing
from datetime import date, datetime

import pandas as pd

from scripts.nse_live_technicals import indicators
from stock_agents.common.config import load_settings
from stock_agents.ingest.nse_stocks import SERIES, candles, path, root
from stock_agents.jobs.pipelines import TZ, market_calendar


def reconcile(day, baseline, payload):
    records = {row["ISIN"]:row for row in csv.DictReader(io.StringIO(payload))
               if row["SctySrs"] in SERIES}
    valid = {bar[0]:bar for bar in candles(payload,day)}
    if len(valid)<len(baseline)*.8:
        raise ValueError("Incomplete NSE exchange file")
    result = []
    for item in baseline:
        isin = item["isin"]
        row = records.get(isin)
        bar = valid.get(isin)
        if not row:
            status = "Absent from final file"
        elif row["TckrSymb"].strip()!=item["ticker"]:
            status = "Symbol mismatch"
        elif not int(row["TtlTradgVol"] or 0):
            status = "Zero volume"
        elif not bar:
            status = "Invalid bar"
        else:
            status = "Verified"
        result.append({**item, "session":str(day), "status":status,
                       "official_close":bar[5] if status=="Verified" else None,
                       "volume":int(row["TtlTradgVol"] or 0) if row else None})
    return result


def audit(day, baseline_path):
    schedule = market_calendar().schedule(day,day)
    if schedule.empty or datetime.now(TZ)<schedule.market_close.iloc[0]:
        raise RuntimeError("Wait for the NSE session to close")
    with baseline_path.open(encoding="utf-8-sig") as f:
        baseline = list(csv.DictReader(f))
    if len({r["ticker"] for r in baseline}) != 3245 or len(baseline)!=3245 or sum(
            r["pending_at_1507"]=="1" for r in baseline)!=168:
        raise ValueError("Unexpected frozen directory or missing-price cohort")
    archive_path = root() / "nifty-history" / "bhavcopy" / f"{day}.zip"
    with zipfile.ZipFile(archive_path) as z:
        name, = [n for n in z.namelist() if n.lower().endswith(".csv")]
        results = reconcile(day, baseline, z.read(name).decode("utf-8-sig"))
    frames = []
    with closing(sqlite3.connect(path().as_uri()+"?mode=ro",uri=True)) as db:
        for i in range(0,len(results),200):
            data = {}
            for item in results[i:i+200]:
                bars = db.execute("""SELECT date,close,high,low,volume FROM bars
                                      WHERE isin=? AND date<=? ORDER BY date""",
                                  (item["isin"],str(day))).fetchall()
                item["last_trade"] = bars[-1][0] if bars else None
                if item["status"]=="Verified" and (not bars or bars[-1][0]!=str(day)
                        or bars[-1][1]!=item["official_close"] or bars[-1][4]!=item["volume"]):
                    raise RuntimeError(f"Stored bar differs from exchange for {item['ticker']}")
                if bars:
                    data[item["ticker"]] = bars
            if data:
                fields = [pd.DataFrame({t:pd.Series([b[k] for b in bars],index=range(-len(bars),0))
                                        for t,bars in data.items()}).sort_index() for k in range(1,5)]
                frames.append(indicators(*fields))
    frame = pd.DataFrame(results).set_index("ticker")
    metrics = pd.concat(frames).reindex(frame.index)
    if len(metrics.columns)!=25:
        raise RuntimeError("Unexpected indicator count")
    frame["missing_indicators"] = [",".join(metrics.columns[row]) for row in metrics.isna().to_numpy()]
    frame = frame.join(metrics.round(4))
    cohort = frame[frame.pending_at_1507=="1"]
    for label,table in [("all",frame), ("original-168",cohort),
                        ("pending",cohort[cohort.status!="Verified"])]:
        dest = load_settings().paths.log_dir / "price-coverage" / f"nse-close-{label}-{day}.csv"
        table.to_csv(dest.with_suffix(".tmp"),encoding="utf-8-sig")
        dest.with_suffix(".tmp").replace(dest)
        print(label,len(table),table.status.value_counts().to_dict(),
              "all 25 on session",sum((table.status=="Verified") & (table.missing_indicators=="")))


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--date",type=date.fromisoformat,required=True)
    args=parser.parse_args()
    audit(args.date,load_settings().paths.log_dir/"price-coverage"/f"nse-baseline-all-{args.date}.csv")
