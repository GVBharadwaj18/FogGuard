"""Phase 5b. Model comparison (design.md §6.5): LightGBM vs XGBoost vs CatBoost vs Random Forest.

Same inputs (the feature set chosen by gate 1), same rows, same early stopping on validation, same metrics.
Gradient-boosting models train one model per quantile (0.1 / 0.5 / 0.9). Random Forest has no quantile loss, so it
is compared on its point prediction only and cannot ship (the app needs a range).
The winner is the shippable model with the lowest validation MAE; it must still pass gate 2 (>= 10% better than the
better baseline). Writes model/choice.json, reports/model_comparison.md and the winner's model files.
Run after train/train_models.py: python train/compare_models.py
"""
import json
import pathlib
import sys
import time

import lightgbm as lgb
import numpy as np
import pandas as pd
import xgboost as xgb
from catboost import CatBoostRegressor, Pool
from sklearn.ensemble import RandomForestRegressor

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from eval.evaluate import metrics  # noqa: E402
from train.baselines import predict_b1  # noqa: E402

P, MODEL = ROOT / "data" / "processed", ROOT / "model"
PARAMS = json.loads((ROOT / "config" / "params.json").read_text())
M = PARAMS["model"]
QS, NAMES = [0.1, 0.5, 0.9], ["q10", "q50", "q90"]


def load(split, cats, feats):
    r = pd.read_parquet(P / f"rows_{split}.parquet")
    r["type_code"] = pd.Categorical(r.type_code.astype(str), categories=cats)
    return r, r[feats]


def sort3(cols):
    p = np.sort(np.column_stack(cols), axis=1)  # quantiles can't cross
    return p[:, 0], p[:, 1], p[:, 2]


def fit_lightgbm(xtr, ytr, xva, yva, feats):
    v = json.loads((MODEL / "choice.json").read_text())["lgbm_star"][-2:].lower()
    bs = [lgb.Booster(model_file=str(MODEL / f"lgbm_{v}_{n}.txt")) for n in NAMES]  # already trained in Phase 5
    return lambda x: sort3([b.predict(x) for b in bs])


def fit_xgboost(xtr, ytr, xva, yva, feats):
    dtr = xgb.DMatrix(xtr, ytr, enable_categorical=True)
    dva = xgb.DMatrix(xva, yva, enable_categorical=True)
    bs = []
    for q, n in zip(QS, NAMES):
        p = {"objective": "reg:quantileerror", "quantile_alpha": q, "tree_method": "hist", "grow_policy": "lossguide",
             "max_leaves": M["num_leaves"], "max_depth": 0, "learning_rate": M["learning_rate"],
             "min_child_weight": M["min_data_in_leaf"], "colsample_bytree": M["feature_fraction"], "seed": 0}
        b = xgb.train(p, dtr, M["max_trees"], evals=[(dva, "val")], early_stopping_rounds=M["early_stop"], verbose_eval=False)
        b.save_model(MODEL / f"xgb_{n}.json")
        bs.append(b)
    return lambda x: sort3([b.predict(xgb.DMatrix(x, enable_categorical=True), iteration_range=(0, b.best_iteration + 1)) for b in bs])


def fit_catboost(xtr, ytr, xva, yva, feats):
    cat = [feats.index("type_code")]
    to_str = lambda x: x.assign(type_code=x.type_code.astype(str))
    ptr, pva = Pool(to_str(xtr), ytr, cat_features=cat), Pool(to_str(xva), yva, cat_features=cat)
    ms = []
    for q, n in zip(QS, NAMES):
        m = CatBoostRegressor(loss_function=f"Quantile:alpha={q}", iterations=M["max_trees"], learning_rate=M["learning_rate"],
                              depth=6, od_type="Iter", od_wait=M["early_stop"], random_seed=0, verbose=False, thread_count=-1)
        m.fit(ptr, eval_set=pva, use_best_model=True)
        m.save_model(str(MODEL / f"catboost_{n}.cbm"))
        ms.append(m)
    return lambda x: sort3([m.predict(Pool(to_str(x), cat_features=cat)) for m in ms])


def fit_random_forest(xtr, ytr, xva, yva, feats):
    enc = lambda x: x.assign(type_code=x.type_code.cat.codes)
    # max_samples keeps 3.6 M rows tractable; min_samples_leaf matches the boosters' min_data_in_leaf
    m = RandomForestRegressor(n_estimators=100, min_samples_leaf=M["min_data_in_leaf"], max_samples=0.1,
                              max_features=M["feature_fraction"], n_jobs=-1, random_state=0)
    m.fit(enc(xtr), ytr)
    return lambda x: (None, m.predict(enc(x)), None)


MODELS = {"LightGBM": (fit_lightgbm, True), "XGBoost": (fit_xgboost, True), "CatBoost": (fit_catboost, True),
          "Random Forest": (fit_random_forest, False)}


def main():
    t0 = time.time()
    choice = json.loads((MODEL / "choice.json").read_text())
    feats, cats = choice["features"], choice["type_code_categories"]
    tr, xtr = load("train", cats, feats)
    va, xva = load("val", cats, feats)
    te, xte = load("test", cats, feats)
    import pickle
    b1 = pickle.load(open(MODEL / "b1_tables.pkl", "rb"))
    val, test, secs = {}, {}, {}
    for name, data in [("B0 persistence", None), ("B1 historical quantiles", None)]:
        pv = (None, np.zeros(len(va)), None) if name.startswith("B0") else predict_b1(b1, va)
        pt = (None, np.zeros(len(te)), None) if name.startswith("B0") else predict_b1(b1, te)
        val[name], test[name] = metrics(va, pv[1], pv[0], pv[2]), metrics(te, pt[1], pt[0], pt[2])
    for name, (fit, _) in MODELS.items():
        t = time.time()
        print(f"fitting {name} ({t - t0:.0f} s)", flush=True)
        predict = fit(xtr, tr.label_delta, xva, va.label_delta, feats)
        secs[name] = time.time() - t
        pv, pt = predict(xva), predict(xte)
        val[name], test[name] = metrics(va, pv[1], pv[0], pv[2]), metrics(te, pt[1], pt[0], pt[2])
        print(f"  {name}: val MAE {val[name]['MAE']:.2f}, test MAE {test[name]['MAE']:.2f} ({secs[name]:.0f} s)", flush=True)

    shippable = [n for n, (_, ok) in MODELS.items() if ok]
    best = min(shippable, key=lambda n: val[n]["MAE"])
    # A challenger must beat LightGBM by >= 1% on validation; smaller gaps are noise and LightGBM already has the
    # Lambda tree walker and parity test (design.md §6.5).
    if val[best]["MAE"] > (1 - M["challenger_min_gain"]) * val["LightGBM"]["MAE"]:
        best = "LightGBM"
    base = min(val["B0 persistence"]["MAE"], val["B1 historical quantiles"]["MAE"])
    ships = best if val[best]["MAE"] <= (1 - M["lgbm_min_gain_vs_baseline"]) * base else "B1 historical quantiles"
    ships = choice["lgbm_star"] if ships == "LightGBM" else ships  # export.py and backtest.py read "LGBM-V1/V2"
    choice.update({"compared": {n: {"val_mae": val[n]["MAE"], "test_mae": test[n]["MAE"]} for n in val},
                   "best_model": best, "shipped": ships})
    (MODEL / "choice.json").write_text(json.dumps(choice, indent=2, default=float), encoding="utf-8")
    write_report(val, test, secs, best, ships, base)
    print(f"best: {best}; shipped: {ships} ({time.time() - t0:.0f} s)")


def write_report(val, test, secs, best, ships, base):
    from train.train_models import table
    md = ["# Model comparison (Phase 5b)", "",
          "Written by `train/compare_models.py`. Same inputs, rows and early stopping for every model; errors are minutes "
          "of delay change. Random Forest has no quantile loss, so it is compared on its point prediction and cannot ship.", "",
          f"- **Best shippable model on validation: {best}** (MAE {val[best]['MAE']:.2f}; better baseline {base:.2f}).",
          f"- **Shipped: {ships}.** The choice uses validation only; test is reported for information.", "",
          "| Model | Training time |", "|---|---|"] + [f"| {n} | {s / 60:.1f} min |" for n, s in secs.items()] + [
          "", "## Validation (1–18 Jan 2026)", "", table(val), "", "## Test (19 Jan – 7 Feb 2026)", "", table(test), ""]
    (ROOT / "reports" / "model_comparison.md").write_text("\n".join(md), encoding="utf-8")


if __name__ == "__main__":
    main()
