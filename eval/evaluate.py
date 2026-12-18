"""Phase 5. Metrics and breakdowns (design.md §6.2). Used by train/train_models.py."""
import numpy as np
import pandas as pd
from sklearn.metrics import f1_score

CAT_BINS = [-np.inf, 15, 60, 180, np.inf]  # predicted delay at j: <=15 / 16-60 / 61-180 / >180 min
CAT_NAMES = ["<=15", "16-60", "61-180", ">180"]


def category(delay):
    return pd.cut(delay, CAT_BINS, labels=CAT_NAMES)


def metrics(rows, q50, q10=None, q90=None):
    """All §6.2 metrics for predicted delay changes (q50 is the point prediction)."""
    y = rows.label_delta.to_numpy()
    err = q50 - y
    out = {
        "rows": len(y),
        "MAE": np.abs(err).mean(),
        "RMSE": np.sqrt((err**2).mean()),
        "R2 (delta)": 1 - (err**2).sum() / ((y - y.mean()) ** 2).sum(),
    }
    true_c = category(rows.delay_j.to_numpy())
    pred_c = category(rows.delay_i.to_numpy() + q50)
    out["category accuracy"] = (true_c == pred_c).mean()
    out["category macro-F1"] = f1_score(true_c.astype(str), pred_c.astype(str), average="macro")
    hub = rows.j_is_hub.to_numpy() == 1
    out["MAE (CNB targets)"] = np.abs(err[hub]).mean()
    if q10 is not None:
        out["q10-q90 coverage"] = ((y >= q10) & (y <= q90)).mean()
    return out


def breakdowns(rows, q50):
    """MAE by the §6.2 breakdown groups."""
    err = np.abs(q50 - rows.label_delta.to_numpy())
    d = rows.assign(abs_err=err)
    groups = {
        "stops ahead": pd.cut(d.stops_ahead, [0, 1, 3, 8, 1000], labels=["1", "2-3", "4-8", "9+"]),
        "train type": d.type_code.astype(str),
        "fog at i (visibility < 1 km)": np.where(d.vis_i < 1000, "fog", "clear"),
        "fog ahead (min visibility < 1 km)": np.where(d.min_vis_ahead < 1000, "fog", "clear"),
        "minutes since report": pd.cut(d.mins_since_report, [-1, 0, 30, 60, 10_000], labels=["0", "1-30", "31-60", "60+"]),
        "week": pd.to_datetime(d.journey_date).dt.strftime("%G-W%V"),
    }
    top = d.j_code.value_counts().index[:10]
    groups["target station (10 busiest)"] = d.j_code.where(d.j_code.isin(top))
    out = {}
    for name, key in groups.items():
        out[name] = d.groupby(key, observed=True).abs_err.agg(["size", "mean"]).rename(columns={"size": "rows", "mean": "MAE"})
    return out
