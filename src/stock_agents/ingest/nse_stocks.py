"""Stock-level NSE equity history, independent of index membership and rankings."""
import csv
import io
import math
import sqlite3
import zipfile
from contextlib import closing
from datetime import date

from stock_agents.common.config import load_settings
from stock_agents.ingest.company_news import DIRECTORIES
from stock_agents.sources.nse import NSEClient

SERIES = {"EQ", "BE", "BZ", "SM", "ST", "SZ"}


def root():
    return load_settings().paths.raw_dir / "nse"


def path():
    return root() / "stock-technicals.sqlite3"


def listings(client):
    result = {}
    for board, url in DIRECTORIES.items():
        payload = client._get(url).content.decode("utf-8-sig")
        count = 0
        for row in csv.DictReader(io.StringIO(payload)):
            r = {k.strip().replace(" ", "_"): (v or "").strip() for k, v in row.items() if k}
            symbol = r["SYMBOL"]
            if not symbol or symbol.endswith("-RE") or r["SERIES"] not in SERIES:
                continue
            if len(r["ISIN_NUMBER"]) != 12 or symbol in result:
                raise ValueError(f"Invalid NSE identity for {symbol}")
            result[symbol] = (symbol, r["NAME_OF_COMPANY"], r["ISIN_NUMBER"], r["SERIES"])
            count += 1
        if count < (2000 if board == "equities" else 300):
            raise ValueError("Incomplete NSE directory")
    return list(result.values())


def candles(payload, day):
    reader = csv.reader(io.StringIO(payload))
    header = next(reader)
    legacy = "TIMESTAMP" in header
    keys = ("SERIES ISIN TIMESTAMP OPEN HIGH LOW CLOSE TOTTRDQTY" if legacy else
            "SctySrs ISIN TradDt OpnPric HghPric LwPric ClsPric TtlTradgVol")
    indices = [header.index(k) for k in keys.split()]
    expected = day.strftime("%d-%b-%Y").upper() if legacy else day.isoformat()
    seen = set()
    for row in reader:
        if not row or row[indices[0]] not in SERIES:
            continue
        _, isin, stamp, op, hi, lo, close, volume = (row[i] for i in indices)
        if stamp.upper() != expected:
            raise ValueError(f"Wrong trading date for {day}")
        if not isin or not volume or int(volume) <= 0:
            continue
        o, h, l, c = map(float, (op, hi, lo, close))
        if not (0 < l <= min(o, c) <= max(o, c) <= h and math.isfinite(h)):
            continue
        if isin in seen:
            raise ValueError(f"Duplicate NSE equity {isin} on {day}")
        seen.add(isin)
        yield isin, day.isoformat(), o, h, l, c, int(volume)


def refresh():
    files = sorted((root() / "nifty-history" / "bhavcopy").glob("????-??-??.zip"))
    if not files:
        raise RuntimeError("Run the NSE history backfill first")
    with closing(NSEClient()) as client:
        stocks = listings(client)
    with closing(sqlite3.connect(path(), timeout=30)) as db:
        db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS listings(ticker TEXT PRIMARY KEY, company_name TEXT, isin TEXT, series TEXT);
            CREATE TABLE IF NOT EXISTS bars(isin TEXT, date TEXT, open REAL, high REAL, low REAL,
                close REAL, volume INTEGER, PRIMARY KEY(isin,date)) WITHOUT ROWID;
            CREATE TABLE IF NOT EXISTS imported(day TEXT PRIMARY KEY, modified INTEGER);
        """)
        saved = dict(db.execute("SELECT day,modified FROM imported"))
        with db:
            db.execute("DELETE FROM listings")
            db.executemany("INSERT INTO listings VALUES(?,?,?,?)", stocks)
            for f in files:
                stamp = f.stat().st_mtime_ns
                if saved.get(f.stem) == stamp:
                    continue
                with zipfile.ZipFile(f) as archive:
                    name, = [n for n in archive.namelist() if n.lower().endswith(".csv")]
                    rows = list(candles(archive.read(name).decode("utf-8-sig"), date.fromisoformat(f.stem)))
                if len(rows) < 1000:
                    raise ValueError(f"Incomplete equity archive {f.stem}")
                db.executemany("INSERT OR REPLACE INTO bars VALUES(?,?,?,?,?,?,?)", rows)
                db.execute("INSERT OR REPLACE INTO imported VALUES(?,?)", (f.stem, stamp))
        print("NSE stock directory", len(stocks), "archives", len(files), "through", files[-1].stem)


def query(sql, args=()):
    if not path().is_file():
        return []
    with closing(sqlite3.connect(path().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        return [dict(row) for row in db.execute(sql, args)]


def directory():
    return query("""SELECT l.*, b.date AS last_trade, b.close AS official_close
                    FROM listings l LEFT JOIN bars b ON b.isin=l.isin
                      AND b.date=(SELECT MAX(date) FROM bars WHERE isin=l.isin)
                    ORDER BY l.ticker""")


def listing(ticker):
    rows = query("SELECT * FROM listings WHERE ticker=?", (ticker.upper(),))
    return rows[0] if rows else None


def live_quote(ticker):
    from stock_agents.ingest.nse_live import snapshots
    quote = snapshots([ticker]).get(ticker)
    if quote and (listing(ticker) or {}).get("isin") == quote["isin"]:
        return quote
    return None


def append_live(bars, quote):
    if quote and (not bars or bars[-1]["date"] < quote["date"]):
        bars.append({**quote, "adj_close": None, "source": "angel_one_provisional"})
    return bars


def history(ticker, cutoff=""):
    return query("""SELECT b.date, b.open, b.high, b.low, b.close, b.volume,
                    'nse_bhavcopy' AS source, NULL AS adj_close
                    FROM listings l JOIN bars b ON b.isin=l.isin
                    WHERE l.ticker=? AND b.date>=? ORDER BY b.date""", (ticker.upper(), cutoff))


if __name__ == "__main__":
    refresh()
