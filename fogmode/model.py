"""Pure-Python evaluator for LightGBM dump_model() JSON, plus the out-of-range guard (design.md §6.4).

Lambda has no ML library; this must match booster.predict within 1e-6 (tests/test_parity.py).
"""
import json
import math
import pathlib


def load_model(model_dir):
    d = pathlib.Path(model_dir)
    meta = json.loads((d / "meta.json").read_text())
    trees = {q: [t["tree_structure"] for t in json.loads((d / f"delay_{q}.json").read_text())["tree_info"]]
             for q in ("q10", "q50", "q90")}
    b1 = json.loads((d / "b1.json").read_text())
    return {"meta": meta, "trees": trees, "b1": b1}


def _decide(node, x):
    v = x[node["split_feature"]]
    if node["decision_type"] == "==":  # categorical: left if the category is in the split's set
        if v is None or math.isnan(v) or v < 0:
            return node["right_child"]
        return node["left_child"] if int(v) in {int(c) for c in str(node["threshold"]).split("||")} else node["right_child"]
    missing = node["missing_type"]
    if v is None or math.isnan(v):
        if missing != "NaN":
            v = 0.0  # LightGBM treats NaN as 0 unless the split learned a NaN direction
        else:
            return node["left_child"] if node["default_left"] else node["right_child"]
    if missing == "Zero" and abs(v) <= 1e-35:
        return node["left_child"] if node["default_left"] else node["right_child"]
    return node["left_child"] if v <= node["threshold"] else node["right_child"]


def raw_predict(trees, x):
    """Sum of leaf values for one feature vector x (list in model feature order; NaN = missing)."""
    total = 0.0
    for node in trees:
        while "leaf_value" not in node:
            node = _decide(node, x)
        total += node["leaf_value"]
    return total


def vector(meta, features):
    """Feature dict -> vector in model order. type_code becomes its category index (-1 if unknown)."""
    x = []
    for name in meta["features"]:
        v = features.get(name)
        if name == "type_code":
            cats = meta["type_code_categories"]
            v = cats.index(v) if v in cats else -1
        x.append(float("nan") if v is None else float(v))
    return x


def in_range(model, features):
    """False if any input is outside its training range or type_code is unknown (then use B1)."""
    meta = model["meta"]
    for name, v in zip(meta["features"], vector(meta, features)):
        lo, hi = meta["ranges"].get(name, (None, None))
        if (name == "type_code" and v < 0) or (lo is not None and not math.isnan(v) and not lo <= v <= hi):
            return False
    return True


def predict_quantiles(model, features):
    """(q10, q50, q90) of the delay change, sorted; None if any input is outside its training range (use B1)."""
    if not in_range(model, features):
        return None
    x = vector(model["meta"], features)
    return widen(model["meta"], sorted(raw_predict(model["trees"][q], x) for q in ("q10", "q50", "q90")))


def widen(meta, q):
    """Sorted (q10, q50, q90) with q10-q90 widened by the validation calibration (train/export.py)."""
    c = meta.get("interval_widen_min", 0.0)
    return (q[0] - c, q[1], q[2] + c)


def predict_b1(model, train_no, i_station_no, j_station_no, type_code, stops_ahead):
    """B1 fallback (design.md §6.1): most specific table with >= 10 samples, else a change of 0."""
    b1 = model["b1"]
    bucket = "1" if stops_ahead <= 1 else "2-3" if stops_ahead <= 3 else "4-8" if stops_ahead <= 8 else "9+"
    for table, key in (("pair", f"{train_no}|{i_station_no}|{j_station_no}"), ("type_bucket", f"{type_code}|{bucket}"),
                       ("bucket", bucket)):
        if key in b1[table]:
            return tuple(b1[table][key])
    return (0.0, 0.0, 0.0)
