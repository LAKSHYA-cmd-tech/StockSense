import numpy as np

from stockai.models.dataset import FEATURE_SETS, build_frame, latest_window, make_sequences, prepare
from stockai.models.evaluate import evaluate

FEATS = FEATURE_SETS["full"]


def test_make_sequences_shape_and_order():
    X = np.arange(20, dtype=float).reshape(10, 2)
    s = make_sequences(X, 4)
    assert s.shape == (7, 4, 2)
    np.testing.assert_array_equal(s[0], X[0:4])
    np.testing.assert_array_equal(s[-1], X[6:10])


def test_target_is_next_day_return_and_direction(prices):
    f = build_frame(prices)
    assert np.isclose(f["target"].iloc[100], f["ret"].iloc[101])
    assert f["target_up"].iloc[100] == float(f["ret"].iloc[101] >= 0)
    assert np.isnan(f["target"].iloc[-1]) and np.isnan(f["target_up"].iloc[-1])
    for col in FEATS:
        assert col in f


def test_split_is_chronological_and_scaler_uses_train_only(prices):
    f = build_frame(prices)
    d = prepare(f, FEATS, window=20)
    labeled = f.dropna(subset=FEATS + ["target"])
    train_rows = labeled[FEATS].iloc[: d.n_train_rows]
    np.testing.assert_allclose(d.scaler.mean_, train_rows.mean().values, rtol=1e-6, atol=1e-9)
    assert len(d.X_train) and len(d.X_val) and len(d.X_test)
    assert d.X_test.shape[1:] == (20, len(FEATS))
    assert set(np.unique(d.d_train)) <= {0.0, 1.0}
    # every test date is after the end of the training rows
    assert d.test_dates.min() > labeled.index[d.n_train_rows - 1]
    assert d.test_dates.is_monotonic_increasing


def test_latest_window_uses_most_recent_rows(prices):
    f = build_frame(prices)
    d = prepare(f, FEATS, window=20)
    X = latest_window(f, FEATS, 20, d.scaler)
    assert X.shape == (1, 20, len(FEATS))
    expected_last = np.clip(d.scaler.transform(f[FEATS].iloc[[-1]].values)[0], -6, 6)
    np.testing.assert_allclose(X[0, -1], expected_last, rtol=1e-5)


def test_evaluate_perfect_wrong_and_probability():
    close = np.array([100.0, 100.0, 100.0, 100.0])
    actual = np.array([1.0, -2.0, 0.5, -1.0])
    perfect = evaluate(actual, actual, close)
    assert perfect["rmse"] == 0 and perfect["directional_accuracy"] == 100
    wrong = evaluate(actual, -actual, close)
    assert wrong["directional_accuracy"] == 0
    # direction comes from P(up) when given; 0.52 is not a confident call
    m = evaluate(actual, np.zeros(4), close, prob_up=np.array([0.7, 0.3, 0.52, 0.8]))
    assert m["directional_accuracy"] == 75
    assert m["confident_coverage"] == 75 and np.isclose(m["confident_accuracy"], 200 / 3)
