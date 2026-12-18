"""Pure-Python evaluator for LightGBM dump_model() JSON, plus the out-of-range guard. design.md §6.4.

Phase 5. Lambda has no ML library; this must match booster.predict within 1e-6.
"""


def load_model(model_dir) -> dict:
    raise NotImplementedError("Phase 5")


def predict_quantiles(model, features: dict) -> tuple[float, float, float] | None:
    raise NotImplementedError("Phase 5")
