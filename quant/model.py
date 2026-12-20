"""A small, reproducible on-device classifier. No external model or keys."""

import numpy as np

FEATURES = ("单日涨跌", "5 日动量", "20 日动量", "20 日波动", "均线偏离")


def _fit(x, y, query):
    # Fit scaling, majority class and coefficients on training data only.
    mean, std = x.mean(0), x.std(0)
    scale = np.where(std > 1e-8, std, 1)
    x = np.clip((x - mean) / scale, -5, 5)
    q = np.clip((query - mean) / scale, -5, 5)
    w = np.zeros(x.shape[1])
    intercept = 0.0
    for _ in range(120):
        residual = 1 / (1 + np.exp(-(x @ w + intercept))) - y
        w -= 0.25 * (x.T @ residual / len(y) + 0.12 * w)
        intercept -= 0.25 * residual.mean()
    return 1 / (1 + np.exp(-(q @ w + intercept))), q * w


def model_review(bars: list[dict]) -> dict | None:
    """Each label is next close > current close. Last feature has no label."""
    if len(bars) < 181:
        return None
    close = np.array([b["close"] for b in bars[-521:]], dtype=float)
    windows = np.lib.stride_tricks.sliding_window_view(close, 21)
    returns = np.diff(windows, axis=1) / windows[:, :-1]
    x = np.column_stack(
        (
            returns[:, -1],
            windows[:, -1] / windows[:, -6] - 1,
            windows[:, -1] / windows[:, 0] - 1,
            returns.std(1),
            windows[:, -1] / windows[:, 1:].mean(1) - 1,
        )
    )
    y = (np.diff(close[20:]) > 0).astype(float)
    split = len(y) - 60
    pred, _ = _fit(x[:split], y[:split], x[split:-1])
    test = y[split:]
    score, contributions = _fit(x[:-1], y, x[-1:])
    return {
        "score": round(float(score[0]) * 100, 1),
        "accuracy": round(float(((pred >= 0.5) == test).mean()) * 100, 1),
        "baseline": round(float(((y[:split].mean() >= 0.5) == test).mean()) * 100, 1),
        "samples": len(y),
        "test_size": len(test),
        "test_start": bars[-60]["date"],
        "test_end": bars[-1]["date"],
        "factors": {k: round(float(v), 4) for k, v in zip(FEATURES, contributions[0])},
    }
