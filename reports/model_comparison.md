# Model comparison (Phase 5b)

Written by `train/compare_models.py`. Same inputs, rows and early stopping for every model; errors are minutes of delay change. Random Forest has no quantile loss, so it is compared on its point prediction and cannot ship.

- **Lowest validation MAE: XGBoost** (36.78 vs LightGBM 36.81, 0.1% lower; better baseline 41.88).
- **Shipped: LightGBM.** A challenger must be at least 1% better than LightGBM to replace it; this rule was added after seeing the near-tie, because LightGBM already has the Lambda walker and parity test. The choice uses validation only; test is reported for information.

| Model | Training time |
|---|---|
| LightGBM | reused from Phase 5 |
| XGBoost | 45.0 min |
| CatBoost | 29.9 min |
| Random Forest | 1.1 min |

## Validation (1–18 Jan 2026)

| Model | rows | MAE | RMSE | R2 (delta) | category accuracy | category macro-F1 | MAE (CNB targets) | q10-q90 coverage |
|---|---|---|---|---|---|---|---|---|
| B0 persistence | 202,221 | 46.6 | 79.8 | -0.236 | 0.551 | 0.564 | 43.5 | — |
| B1 historical quantiles | 202,221 | 41.9 | 75.5 | -0.107 | 0.627 | 0.635 | 38.2 | 0.636 |
| LightGBM | 202,221 | 36.8 | 60.6 | 0.287 | 0.625 | 0.618 | 34.7 | 0.784 |
| XGBoost | 202,221 | 36.8 | 60.6 | 0.287 | 0.626 | 0.619 | 34.6 | 0.774 |
| CatBoost | 202,221 | 37.0 | 58.8 | 0.329 | 0.614 | 0.599 | 35.6 | 0.794 |
| Random Forest | 202,221 | 42.9 | 66.3 | 0.146 | 0.587 | 0.555 | 41.4 | — |

## Test (19 Jan – 7 Feb 2026)

| Model | rows | MAE | RMSE | R2 (delta) | category accuracy | category macro-F1 | MAE (CNB targets) | q10-q90 coverage |
|---|---|---|---|---|---|---|---|---|
| B0 persistence | 220,193 | 36.2 | 67.6 | -0.118 | 0.554 | 0.575 | 35.6 | — |
| B1 historical quantiles | 220,193 | 31.5 | 63.8 | 0.005 | 0.649 | 0.652 | 31.2 | 0.719 |
| LightGBM | 220,193 | 30.9 | 59.4 | 0.135 | 0.609 | 0.627 | 30.2 | 0.767 |
| XGBoost | 220,193 | 30.8 | 59.5 | 0.134 | 0.610 | 0.628 | 30.2 | 0.760 |
| CatBoost | 220,193 | 30.9 | 58.0 | 0.177 | 0.597 | 0.617 | 30.1 | 0.777 |
| Random Forest | 220,193 | 32.3 | 56.9 | 0.207 | 0.565 | 0.581 | 31.5 | — |
