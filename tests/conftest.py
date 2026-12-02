import numpy as np
import pandas as pd
import pytest

from stockai import store


@pytest.fixture(autouse=True)
def temp_db(tmp_path):
    """Every test gets its own empty SQLite database."""
    store.configure(f"sqlite:///{(tmp_path / 'test.db').as_posix()}")
    yield
    store.engine().dispose()


@pytest.fixture
def prices():
    """400 business days of synthetic OHLCV data (random walk)."""
    rng = np.random.default_rng(0)
    idx = pd.bdate_range("2024-01-01", periods=400)
    close = 1000 * np.exp(np.cumsum(rng.normal(0, 0.01, len(idx))))
    open_ = close * (1 + rng.normal(0, 0.003, len(idx)))
    high = np.maximum(open_, close) * 1.005
    low = np.minimum(open_, close) * 0.995
    vol = rng.integers(1_000_000, 5_000_000, len(idx))
    df = pd.DataFrame({"Open": open_, "High": high, "Low": low, "Close": close, "Volume": vol}, index=idx)
    df.index.name = "Date"
    return df
