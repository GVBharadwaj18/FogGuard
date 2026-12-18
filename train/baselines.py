"""Phase 5. Baselines (design.md §6.1).

B0 persistence: the delay stays as it is now (change = 0).
B1 historical quantiles: q10/q50/q90 of the delay change for (train, i, j) on training dates; if fewer than 10 samples,
   (type_code, stops_ahead bucket); if fewer than 10 there too, the stops_ahead bucket over all trains.
"""
import numpy as np
import pandas as pd

QS = [0.1, 0.5, 0.9]
MIN_N = 10


def bucket(stops_ahead):
    return pd.cut(stops_ahead, [0, 1, 3, 8, 1000], labels=["1", "2-3", "4-8", "9+"]).astype(str)


def _table(base, keys):
    g = base.groupby(keys, observed=True).label_delta
    t = g.quantile(QS).unstack()
    t.columns = ["q10", "q50", "q90"]
    t["n"] = g.size()
    return t[t.n >= MIN_N].drop(columns="n")


def fit_b1(train_rows):
    """Quantile tables from training rows. One sample per (run, i, j): the as_of = report time row."""
    base = train_rows[train_rows.mins_since_report == 0].assign(bucket=lambda d: bucket(d.stops_ahead),
                                                                  type_code=lambda d: d.type_code.astype(str))
    return {"pair": _table(base, ["train_no", "i_station_no", "j_station_no"]),
            "type_bucket": _table(base, ["type_code", "bucket"]),
            "bucket": _table(base, ["bucket"])}


KEYS = {"pair": ["train_no", "i_station_no", "j_station_no"], "type_bucket": ["type_code", "bucket"], "bucket": ["bucket"]}


def save_b1(b1, folder):
    """Parquet, not pickle: loading a pickle can run code, and model files get passed between teammates."""
    for name, t in b1.items():
        t.reset_index().to_parquet(folder / f"b1_{name}.parquet", index=False)


def load_b1(folder):
    return {name: pd.read_parquet(folder / f"b1_{name}.parquet").set_index(keys) for name, keys in KEYS.items()}


def predict_b1(b1, rows):
    """Returns q10, q50, q90 arrays; each row uses the most specific table with >= 10 samples."""
    d = rows.assign(bucket=bucket(rows.stops_ahead), type_code=rows.type_code.astype(str))
    out = np.full((len(d), 3), np.nan)
    for name, keys in [("bucket", ["bucket"]), ("type_bucket", ["type_code", "bucket"]),
                       ("pair", ["train_no", "i_station_no", "j_station_no"])]:  # general first, specific overwrites
        m = d[keys].merge(b1[name], left_on=keys, right_index=True, how="left")[["q10", "q50", "q90"]].to_numpy()
        ok = ~np.isnan(m[:, 1])
        out[ok] = m[ok]
    out = np.nan_to_num(out)  # a bucket with < 10 samples everywhere: change = 0
    return out[:, 0], out[:, 1], out[:, 2]
