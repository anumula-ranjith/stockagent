from datetime import date

import pandas as pd
import pytest

from stock_agents.engine.ranker_inputs import snapshot_inputs
from stock_agents.ingest.alternate_factors import cash_dividend
from stock_agents.storage.schema import connect, init_schema


def test_ranker_uses_final_close_and_primary_fundamental_when_both_arrive():
    days = list(pd.bdate_range("2025-01-01", periods=22).date)
    day = days[-1]
    with connect(":memory:") as conn:
        init_schema(conn)
        conn.execute(
            "INSERT INTO index_membership VALUES ('NIFTY500','ABC',?,NULL,?)", [days[0]] * 2
        )
        for session in days:
            conn.execute(
                """INSERT INTO prices_daily (ticker,date,close,adj_close,high,low,volume,source,known_date)
                            VALUES ('ABC',?,100,100,110,90,50,'angel_one',?)""",
                [session, session],
            )
        conn.execute(
            """INSERT INTO prices_daily (ticker,date,close,adj_close,high,low,volume,source,known_date)
                        VALUES ('ABC',?,105,105,110,90,60,'nse_bhavcopy',?)""",
            [day, day],
        )
        for source, value in [("factset_derived", 4), ("factset_formula", 2)]:
            conn.execute(
                """INSERT INTO fundamentals_pit (ticker,metric,value,fiscal_period,source,effective_date,known_date)
                            VALUES ('ABC','peg',?,'test',?,?,?)""",
                [value, source, day, day],
            )
        raw, price_date = snapshot_inputs(conn, day)
        assert price_date == day
        assert raw.at["ABC", "ret_1m"] == pytest.approx(0.05)
        assert raw.at["ABC", "peg"] == 2


def test_dividend_yield_preserves_missing_and_separates_reit_cash_components():
    day = date(2026, 12, 2)
    base = {"exDate": "05-Nov-2026", "isin": "example"}
    event = {
        **base,
        "subject": "Distribution - Rs 5.70 Per Unit Consists Of Rs 1.72 Per Unit As Dividend/ Rs 1.54 Per Unit As Interest",
    }
    assert cash_dividend([event], "example", day) == 1.72
    assert cash_dividend([event, event], "example", day) is None
    assert cash_dividend([event, {**base, "subject": "Demerger"}], "example", day) is None
    assert cash_dividend([event], "other", day) is None
    assert cash_dividend([], "example", day) is None
