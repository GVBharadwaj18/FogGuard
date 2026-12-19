"""Phase 5. Export the shipped model for Lambda (design.md §6.4).

Writes model/delay_q{10,50,90}.json (LightGBM dump), model/meta.json (features, categories, training ranges, choice,
the q10-q90 widening calibrated on validation)
and model/b1.json (B1 quantiles for every (train, i, CNB) pair plus the two fallback tables).
Run after train/train_models.py: python train/export.py
"""
import json
import pathlib

import sys

import lightgbm as lgb
import numpy as np
import pandas as pd

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from train.baselines import load_b1  # noqa: E402

MODEL, P = ROOT / "model", ROOT / "data" / "processed"


def widen(feats, choice, ver):
    """Conformal calibration on validation: minutes to add on each side of q10-q90 so that it covers 80% of val rows."""
    va = pd.read_parquet(P / "rows_val.parquet")
    va["type_code"] = pd.Categorical(va.type_code.astype(str), categories=choice["type_code_categories"])
    p = np.sort(np.column_stack([lgb.Booster(model_file=str(MODEL / f"lgbm_{ver}_{q}.txt")).predict(va[feats])
                                 for q in ("q10", "q50", "q90")]), axis=1)
    y = va.label_delta.to_numpy()
    e = np.maximum(p[:, 0] - y, y - p[:, 2])
    level = min(1.0, np.ceil(0.8 * (len(e) + 1)) / len(e))
    c = max(0.0, float(np.quantile(e, level)))
    cov = ((y >= p[:, 0] - c) & (y <= p[:, 2] + c)).mean()
    assert cov >= 0.8 - 1e-3, cov
    print(f"q10-q90 widened by {c:.2f} min each side: val coverage {((y >= p[:, 0]) & (y <= p[:, 2])).mean():.3f} -> {cov:.3f}")
    return c


def main():
    choice = json.loads((MODEL / "choice.json").read_text())
    feats, ver = choice["features"], choice["lgbm_star"][-2:].lower()
    for q in ("q10", "q50", "q90"):
        booster = lgb.Booster(model_file=str(MODEL / f"lgbm_{ver}_{q}.txt"))
        assert booster.feature_name() == feats, (booster.feature_name(), feats)
        (MODEL / f"delay_{q}.json").write_text(json.dumps(booster.dump_model()), encoding="utf-8")
    tr = pd.read_parquet(P / "rows_train.parquet", columns=[f for f in feats if f != "type_code"])
    ranges = {f: [float(tr[f].min()), float(tr[f].max())] for f in tr.columns}
    meta = {"features": feats, "type_code_categories": choice["type_code_categories"], "ranges": ranges,
            "shipped": choice["shipped"], "lgbm_star": choice["lgbm_star"], "weather_kept": choice["weather_kept"],
            "interval_widen_min": widen(feats, choice, ver)}
    (MODEL / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")

    b1 = load_b1(MODEL)
    hub_no = pd.read_parquet(P / "stops.parquet", columns=["train_no", "station_no", "station_code"]).query("station_code == 'CNB'")
    hub_no = hub_no.drop_duplicates("train_no").set_index("train_no").station_no
    pair = b1["pair"].reset_index()
    pair = pair[pair.j_station_no == pair.train_no.map(hub_no)]  # EvaluateFn only predicts delay at CNB
    out = {"pair": {f"{r.train_no}|{r.i_station_no}|{r.j_station_no}": [r.q10, r.q50, r.q90] for r in pair.itertuples()},
           "type_bucket": {f"{k[0]}|{k[1]}": list(v) for k, v in b1["type_bucket"].iterrows()},
           "bucket": {str(k): list(v) for k, v in b1["bucket"].iterrows()}}
    # Priors for a train with no report yet: its q10/q50/q90 delay at CNB on training dates (>= 10 values), else its type's
    st = pd.read_parquet(P / "stops.parquet", columns=["train_no", "split", "station_code", "delay", "type_code"])
    cnb = st[(st.split == "train") & (st.station_code == "CNB") & st.delay.notna()]
    q = lambda g: [float(x) for x in g.delay.quantile([0.1, 0.5, 0.9])]
    out["cnb_prior"] = {t: q(g) for t, g in cnb.groupby("train_no") if len(g) >= 10}
    out["cnb_prior_type"] = {t: q(g) for t, g in cnb.groupby("type_code") if len(g) >= 10}
    (MODEL / "b1.json").write_text(json.dumps(out), encoding="utf-8")
    print(f"exported {choice['lgbm_star']} ({len(feats)} inputs); b1 pairs to CNB: {len(out['pair']):,}")


if __name__ == "__main__":
    main()
