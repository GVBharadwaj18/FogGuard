"""Phase 6 (plan §2.6): LightGBM quantile model of how a train's delay changes under patchy reports.

Input is the snapshot table from dataset/build_snapshots.py (one row per train, target stop and minute,
features FEATURES_V1, label `label_resid_sec`), NOT the per-stop weather table. Weather enters only as
the FEATURES_V2 experiment in docs/FINAL_PLAN.md, and only if it beats V1 on validation.
"""

from __future__ import annotations

from pathlib import Path

from fogmode.features import FEATURES_V1

ROOT = Path(__file__).resolve().parents[1]
SNAPSHOTS_PATH = ROOT / "data" / "processed" / "snapshots.parquet"
QUANTILES = (0.05, 0.25, 0.5, 0.75, 0.95)


def main() -> None:
    if not SNAPSHOTS_PATH.exists():
        raise SystemExit(f"Missing {SNAPSHOTS_PATH}. Build it with dataset/build_snapshots.py (Phase 5) first.")
    raise SystemExit(
        f"Phase 6 not built yet: train one LightGBM quantile booster per alpha in {QUANTILES} "
        f"on {list(FEATURES_V1)}, export to model/delay_quantiles.json, run the parity test."
    )


if __name__ == "__main__":
    main()
