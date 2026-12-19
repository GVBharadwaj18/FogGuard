"""Phase 5. The pure-Python tree walker matches booster.predict within 1e-6 (design.md §6.4)."""
import json
import math
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
MODEL = ROOT / "model"
if not (MODEL / "meta.json").exists():
    pytest.skip("run train/train_models.py and train/export.py first", allow_module_level=True)
sys.path.insert(0, str(ROOT))
import lightgbm as lgb  # noqa: E402
import pandas as pd  # noqa: E402
from fogmode.model import load_model, predict_b1, predict_quantiles, raw_predict, vector  # noqa: E402

M = load_model(MODEL)
META = M["meta"]
ROWS = pd.read_parquet(ROOT / "data" / "processed" / "rows_val.parquet").sample(1000, random_state=0)
ROWS["type_code"] = pd.Categorical(ROWS.type_code.astype(str), categories=META["type_code_categories"])


@pytest.mark.parametrize("q", ["q10", "q50", "q90"])
def test_walker_matches_lightgbm(q):
    booster = lgb.Booster(model_file=str(MODEL / f"lgbm_{META['lgbm_star'][-2:].lower()}_{q}.txt"))
    expected = booster.predict(ROWS[META["features"]])
    for x_row, e in zip(ROWS[META["features"]].astype({"type_code": str}).to_dict("records"), expected):
        got = raw_predict(M["trees"][q], vector(META, x_row))
        assert abs(got - e) < 1e-6


def test_out_of_range_falls_back():
    row = ROWS[META["features"]].astype({"type_code": str}).iloc[0].to_dict()
    lo, hi = META["ranges"]["delay_i"]
    assert predict_quantiles(M, {**row, "delay_i": hi + 1}) is None
    assert predict_quantiles(M, {**row, "type_code": "NOT-A-TYPE"}) is None
    q = predict_quantiles(M, row)
    assert q is not None and q[0] <= q[1] <= q[2]
    raw = sorted(raw_predict(M["trees"][k], vector(META, row)) for k in ("q10", "q50", "q90"))
    c = META["interval_widen_min"]  # the validation calibration is applied on both sides, the median is untouched
    assert c >= 0 and q == (raw[0] - c, raw[1], raw[2] + c)


def test_b1_fallback_always_answers():
    q = predict_b1(M, "99999", 1, 2, "NOT-A-TYPE", 5)
    assert len(q) == 3 and all(not math.isnan(v) for v in q)
