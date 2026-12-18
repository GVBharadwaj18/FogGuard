"""Phase 6. Sampling (design.md §7.1)."""
import json
import math
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from fogmode.quantiles import _norm_ppf, from_uniform, transfer_minutes, uniforms  # noqa: E402

PARAMS = json.loads((ROOT / "config" / "params.json").read_text())


def test_uniform_streams_are_permutations_of_the_same_strata():
    base = sorted(uniforms(2000, "A"))
    assert sorted(uniforms(2000, "D")) == base and sorted(uniforms(2000, "T")) == base
    assert uniforms(2000, "D") != base  # but in a different order, so A, D and T are not lined up


def test_from_uniform_hits_the_quantiles_and_clips():
    assert from_uniform(10, 20, 50, [0.1, 0.5, 0.9]) == [10, 20, 50]
    assert from_uniform(10, 20, 50, [1.0]) == [110]  # heavier late tail: q90 + 2(q90 - q50)
    assert from_uniform(-200, -150, 2000, [0.0, 1.0]) == [-120, 1440]


def test_transfer_time_median_and_p90():
    t = sorted(transfer_minutes("STANDARD", uniforms(2000, "T"), PARAMS["risk"]["transfer"]))
    assert abs(t[1000] - 8) < 0.1 and abs(t[1800] - 15) < 0.3
    assert sorted(transfer_minutes("STEP_FREE", uniforms(2000, "T"), PARAMS["risk"]["transfer"]))[1000] > 11.9


def test_norm_ppf():
    assert abs(_norm_ppf(0.9) - 1.2815516) < 1e-6 and abs(_norm_ppf(0.01) + 2.3263479) < 1e-6
    assert math.isclose(_norm_ppf(0.5), 0.0, abs_tol=1e-12)
