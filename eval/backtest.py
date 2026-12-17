"""Offline backtest skeleton for calibration, false alarms, flip-flops, and threshold grid (§2.6)."""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from fogmode.params import load_params

ROOT = Path(__file__).resolve().parents[1]
JOURNEYS_PATH = ROOT / "data" / "processed" / "journeys.parquet"


def main() -> None:
    params = load_params()
    if not JOURNEYS_PATH.exists():
        raise FileNotFoundError(f"Missing {JOURNEYS_PATH}. Run scripts/build_indian_rail_dataset.py first.")
    j = pd.read_parquet(JOURNEYS_PATH)
    print(f"Loaded {len(j):,} real connecting journeys (made_rate={j['made'].mean():.3f}).")
    print(f"Policy baseline params: theta_far={params['policy']['theta_alert_far']}, theta_near={params['policy']['theta_alert_near']}, debounce={params['policy']['debounce_evals']}.")
    print("Phase 5 will evaluate assess_risk once per journey-minute and grid-search apply_policy thresholds.")


if __name__ == "__main__":
    main()
