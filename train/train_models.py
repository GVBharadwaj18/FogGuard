"""Phase 5. Train B0, B1, Ridge, LGBM-V1 and LGBM-V2; apply the gates (design.md §6.3); evaluate the test set once.

Writes model/lgbm_v{1,2}_q{10,50,90}.txt, model/choice.json and reports/model_report.md, then runs train/export.py.
Run: python train/train_models.py
"""
import json
import pickle
import pathlib
import sys
import time

import lightgbm as lgb
import numpy as np
import pandas as pd
from sklearn.linear_model import Ridge

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from eval.evaluate import breakdowns, metrics  # noqa: E402
from fogmode.features import FEATURES_V1, FEATURES_V2  # noqa: E402
from train.baselines import fit_b1, predict_b1  # noqa: E402

P, MODEL = ROOT / "data" / "processed", ROOT / "model"
PARAMS = json.loads((ROOT / "config" / "params.json").read_text())
QS = PARAMS["model"]["quantiles"]
NAMES = {0.1: "q10", 0.5: "q50", 0.9: "q90"}


def load(split, cats=None):
    r = pd.read_parquet(P / f"rows_{split}.parquet")
    r["type_code"] = pd.Categorical(r.type_code.astype(str), categories=cats)
    return r


def ridge_matrix(r, mean=None, std=None):
    num = [f for f in FEATURES_V1 if f != "type_code"]
    x = r[num].astype(float)
    flags = x.isna().astype(float).add_suffix("_missing")[[f"{c}_missing" for c in ["delay_trend", "recent_delay_j"]]]
    x = x.fillna(0)
    mean = x.mean() if mean is None else mean
    std = x.std().replace(0, 1) if std is None else std
    return pd.concat([(x - mean) / std, flags, pd.get_dummies(r.type_code, prefix="type", dtype=float)], axis=1), mean, std


def train_lgbm(tr, va, features, q):
    m = PARAMS["model"]
    params = {"objective": "quantile", "alpha": q, "metric": "quantile", "num_leaves": m["num_leaves"],
              "learning_rate": m["learning_rate"], "min_data_in_leaf": m["min_data_in_leaf"],
              "feature_fraction": m["feature_fraction"],
              "verbosity": -1, "seed": 0, "deterministic": True, "force_row_wise": True}
    dtr = lgb.Dataset(tr[features], tr.label_delta, categorical_feature=["type_code"], free_raw_data=False)
    dva = lgb.Dataset(va[features], va.label_delta, reference=dtr)
    return lgb.train(params, dtr, m["max_trees"], valid_sets=[dva],
                     callbacks=[lgb.early_stopping(m["early_stop"], verbose=False), lgb.log_evaluation(200)])


def predict_set(models, r, features):
    p = np.column_stack([models[q].predict(r[features], num_iteration=models[q].best_iteration) for q in QS])
    p.sort(axis=1)  # quantiles can't cross
    return p[:, 0], p[:, 1], p[:, 2]


def main():
    t0 = time.time()
    tr = load("train")
    cats = list(tr.type_code.cat.categories)
    va = load("val", cats)
    print(f"train {len(tr):,} rows, val {len(va):,} rows")

    preds, models = {}, {}
    preds["B0 persistence"] = (None, np.zeros(len(va)), None)
    b1 = fit_b1(tr)
    preds["B1 historical quantiles"] = predict_b1(b1, va)
    xtr, mean, std = ridge_matrix(tr)
    xva, _, _ = ridge_matrix(va, mean, std)
    best = min(((a, Ridge(alpha=a).fit(xtr, tr.label_delta)) for a in [0.1, 1, 10]),
               key=lambda am: np.abs(am[1].predict(xva) - va.label_delta).mean())
    ridge_alpha, ridge = best
    preds["Ridge"] = (None, ridge.predict(xva), None)
    for name, feats in [("LGBM-V1", FEATURES_V1), ("LGBM-V2", FEATURES_V2)]:
        models[name] = {}
        for q in QS:
            print(f"training {name} {NAMES[q]} ({time.time() - t0:.0f} s)")
            models[name][q] = train_lgbm(tr, va, feats, q)
            models[name][q].save_model(MODEL / f"lgbm_{name[-2:].lower()}_{NAMES[q]}.txt", num_iteration=models[name][q].best_iteration)
        preds[name] = predict_set(models[name], va, feats)
    del tr

    val = {k: metrics(va, p[1], p[0], p[2]) for k, p in preds.items()}
    # Gate 1: weather stays unless V2 is worse, overall or on fog rows
    fog = va.fog_hours_12h_i.to_numpy() > 0
    mae = lambda p, mask=slice(None): np.abs(p[1][mask] - va.label_delta.to_numpy()[mask]).mean()
    v1_fog, v2_fog = mae(preds["LGBM-V1"], fog), mae(preds["LGBM-V2"], fog)
    weather_kept = val["LGBM-V2"]["MAE"] <= val["LGBM-V1"]["MAE"] and v2_fog <= v1_fog
    lgbm_star = "LGBM-V2" if weather_kept else "LGBM-V1"
    # Gate 2: LGBM* ships only if >= 10% better than the better baseline
    base_mae = min(val["B0 persistence"]["MAE"], val["B1 historical quantiles"]["MAE"])
    ships = lgbm_star if val[lgbm_star]["MAE"] <= (1 - PARAMS["model"]["lgbm_min_gain_vs_baseline"]) * base_mae else "B1 historical quantiles"
    choice = {"shipped": ships, "lgbm_star": lgbm_star, "weather_kept": weather_kept, "ridge_alpha": ridge_alpha,
              "features": FEATURES_V2 if lgbm_star == "LGBM-V2" else FEATURES_V1, "type_code_categories": cats,
              "val_mae": {k: m["MAE"] for k, m in val.items()}, "val_fog_mae": {"LGBM-V1": v1_fog, "LGBM-V2": v2_fog}}
    (MODEL / "choice.json").write_text(json.dumps(choice, indent=2, default=float), encoding="utf-8")
    print(f"gates: weather kept={weather_kept}, shipped={ships}")

    # Test set: evaluated once, after the choices are frozen
    te = load("test", cats)
    xte, _, _ = ridge_matrix(te, mean, std)
    tp = {"B0 persistence": (None, np.zeros(len(te)), None), "B1 historical quantiles": predict_b1(b1, te),
          "Ridge": (None, ridge.predict(xte), None),
          "LGBM-V1": predict_set(models["LGBM-V1"], te, FEATURES_V1), "LGBM-V2": predict_set(models["LGBM-V2"], te, FEATURES_V2)}
    test = {k: metrics(te, p[1], p[0], p[2]) for k, p in tp.items()}
    ob = pd.cut(te.overdue_min, [-1, 0, 15, 30, 60, 10_000], labels=["0", "1-15", "16-30", "31-60", "60+"])
    silence = pd.DataFrame({"b": ob, "pred": tp[ships][1]}).groupby("b", observed=True).pred.agg(rows="size", pred="median")
    write_report(val, test, choice, breakdowns(te, tp[ships][1]), models[lgbm_star][0.5], v1_fog, v2_fog, ships, silence)

    pickle.dump(b1, open(MODEL / "b1_tables.pkl", "wb"))
    print(f"done in {time.time() - t0:.0f} s")


def table(res):
    cols = list(dict.fromkeys(c for m in res.values() for c in m))
    share = {"R2 (delta)", "category accuracy", "category macro-F1", "q10-q90 coverage"}

    def cell(m, c):
        if c not in m:
            return "—"
        return f"{m[c]:,.0f}" if c == "rows" else f"{m[c]:.3f}" if c in share else f"{m[c]:.1f}"
    lines = ["| Model | " + " | ".join(cols) + " |", "|---|" + "---|" * len(cols)]
    lines += [f"| {k} | " + " | ".join(cell(m, c) for c in cols) + " |" for k, m in res.items()]
    return "\n".join(lines)


def write_report(val, test, choice, bd, booster, v1_fog, v2_fog, ships, silence):
    imp = pd.Series(booster.feature_importance("gain"), index=booster.feature_name()).sort_values(ascending=False)
    imp = (imp / imp.sum() * 100).round(1)
    md = ["# Model report", "", "Written by `train/train_models.py`. Errors are in minutes of delay change (design.md §6).", "",
          "## Decision (gates fixed in advance, applied on validation)", "",
          f"- **Weather kept:** {choice['weather_kept']}. MAE on fog rows: V1 {v1_fog:.1f} → V2 {v2_fog:.1f} min "
          f"({(v1_fog - v2_fog) / v1_fog:+.1%}); overall: V1 {val['LGBM-V1']['MAE']:.1f} → V2 {val['LGBM-V2']['MAE']:.1f} min.",
          f"- **Shipped model: {ships}.** Its validation MAE {val[ships]['MAE']:.1f} vs best baseline "
          f"{min(val['B0 persistence']['MAE'], val['B1 historical quantiles']['MAE']):.1f} (needs to be ≥ 10% lower for LightGBM).", "",
          "## Validation (1–18 Jan 2026)", "", table(val), "",
          "## Test (19 Jan – 7 Feb 2026), evaluated once", "", table(test), "",
          f"## Test breakdowns for the shipped model ({ships}), MAE", ""]
    for name, t in bd.items():
        md += [f"**{name}**", "", "| Group | Rows | MAE |", "|---|---|---|"]
        md += [f"| {k} | {int(r.rows):,} | {r.MAE:.1f} |" for k, r in t.iterrows()] + [""]
    md += ["## Silence check (LightGBM can't enforce it during quantile training, so it is checked here)", "",
           "Median predicted change on test by how overdue the train's next report is. It should not go down as silence grows.", "",
           "| Overdue (min) | Rows | Median predicted change |", "|---|---|---|"]
    md += [f"| {k} | {int(r.rows):,} | {r.pred:+.1f} |" for k, r in silence.iterrows()] + [""]
    md += [f"## Input importance (gain share, {choice['lgbm_star']} median model)", "", "| Input | Share % |", "|---|---|"]
    md += [f"| `{k}` | {v} |" for k, v in imp.items()]
    (ROOT / "reports" / "model_report.md").write_text("\n".join(md) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
