import numpy as np

from stockai import registry
from stockai.models.evaluate import (
    apply_calibrator,
    cross_fit_calibration,
    evaluate,
    fit_calibrator,
    paired_test,
    reliability,
)


def _meta(acc, brier, std=0.05):
    return {"live_key": "lstm_full_cal", "prediction_std": std,
            "pooled_metrics": {"lstm_full_cal": {"directional_accuracy": acc, "brier": brier, "n": 1000}}}


def test_promotion_gate():
    assert registry.gate(_meta(52, 0.25), None) == (True, "first model")
    assert registry.gate(_meta(51.5, 0.2502), _meta(52, 0.25))[0] is True      # within tolerance
    assert registry.gate(_meta(50.0, 0.25), _meta(52, 0.25))[0] is False       # accuracy dropped
    assert registry.gate(_meta(53.0, 0.27), _meta(52, 0.25))[0] is False       # Brier got worse
    assert registry.gate(_meta(55.0, 0.24, std=0.0), None)[0] is False         # constant predictions


def test_p_value_and_paired_test():
    rng = np.random.default_rng(1)
    actual = rng.normal(size=2000)
    good = evaluate(actual, actual, np.full(2000, 100.0))
    coin = evaluate(actual, rng.normal(size=2000), np.full(2000, 100.0))
    assert good["p_value"] < 1e-6 and coin["p_value"] > 0.01
    a = np.array([True] * 30 + [False] * 10)
    b = np.array([False] * 30 + [True] * 10)
    t = paired_test(a, b)
    assert t["a_only_right"] == 30 and t["b_only_right"] == 10 and t["p_value"] < 0.01


def test_calibration_fixes_overconfident_probabilities():
    rng = np.random.default_rng(2)
    n = 4000
    true_p = rng.uniform(0.4, 0.6, n)
    up = (rng.uniform(size=n) < true_p).astype(int)
    overconfident = np.clip(0.5 + (true_p - 0.5) * 4, 0.01, 0.99)   # claims 90% when it's 60%
    folds = np.repeat(np.arange(4), n // 4)
    calibrated = cross_fit_calibration(overconfident, up, folds)
    brier = lambda p: np.mean((p - up) ** 2)  # noqa: E731
    assert brier(calibrated) < brier(overconfident)
    cal = fit_calibrator(overconfident, up)
    assert abs(apply_calibrator(cal, [0.9])[0] - 0.6) < 0.05
    bins = reliability(calibrated, up, bins=5)
    assert sum(b["n"] for b in bins) == n
    assert all(abs(b["mean_pred"] - b["observed"]) < 0.06 for b in bins)


def test_fine_tune_lstm_runs_on_tiny_batch():
    from stockai.models.lstm import build_lstm, fine_tune_lstm, predict

    rng = np.random.default_rng(7)
    X = rng.normal(size=(24, 5, 4)).astype("float32")
    y = rng.normal(size=(24,)).astype("float32")
    d = (y >= 0).astype("float32")
    m = build_lstm(5, 4)
    m, hist = fine_tune_lstm(m, X[:16], y[:16], d[:16], X[16:], y[16:], d[16:], epochs=2, batch_size=8)
    assert len(hist["loss"]) >= 1
    r, p = predict([m], X[:4])
    assert r.shape == (4,) and p.shape == (4,)
