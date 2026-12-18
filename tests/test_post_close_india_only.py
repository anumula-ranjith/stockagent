import pytest

from scripts.post_close_prices import run


def test_legacy_us_job_cannot_refresh_prices():
    with pytest.raises(ValueError, match="Only NSE India"):
        run("us")
