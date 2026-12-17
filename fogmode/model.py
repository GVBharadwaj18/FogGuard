"""Pure-Python LightGBM quantile tree walker + range guard (§2.6, §2.7)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def _eval_tree(node: dict[str, Any], row: list[float]) -> float:
    """Evaluate one LightGBM JSON decision tree without ML runtime libraries."""
    while "leaf_value" not in node:
        idx = int(node["split_feature"])
        val = row[idx]
        thresh = node["threshold"]
        if isinstance(thresh, (int, float)):
            go_left = val <= float(thresh) if node.get("decision_type", "<=") == "<=" else val < float(thresh)
        else:
            go_left = str(val) in set(str(thresh).split("||"))
        node = node["left_child"] if go_left else node["right_child"]
    return float(node["leaf_value"])


class DelayQuantileModel:
    """Runtime evaluator for exported LightGBM quantile boosters (model/delay_quantiles.json)."""

    def __init__(self, payload: dict[str, Any]) -> None:
        self.feature_names: list[str] = list(payload["feature_names"])
        self.quantiles: list[float] = [float(q) for q in payload["quantiles"]]
        self.feature_min: dict[str, float] = {k: float(v) for k, v in payload["feature_min"].items()}
        self.feature_max: dict[str, float] = {k: float(v) for k, v in payload["feature_max"].items()}
        self.models: dict[str, list[dict[str, Any]]] = payload["models"]

    @classmethod
    def from_file(cls, path: str | Path) -> "DelayQuantileModel":
        with open(path, "r", encoding="utf-8") as f:
            return cls(json.load(f))

    def in_range(self, features: dict[str, float]) -> bool:
        for name in self.feature_names:
            if name not in features:
                return False
            val = float(features[name])
            lo = self.feature_min.get(name)
            hi = self.feature_max.get(name)
            if lo is not None and val < lo:
                return False
            if hi is not None and val > hi:
                return False
        return True

    def predict_quantiles(self, features: dict[str, float]) -> list[float] | None:
        """Predict sorted absolute delay quantiles [q05..q95], or None if out of range."""
        if not self.in_range(features):
            return None
        row = [float(features[name]) for name in self.feature_names]
        delay_obs = float(features["delay_obs_sec"])
        preds: list[float] = []
        for q in self.quantiles:
            trees = self.models[str(q)]
            resid = sum(_eval_tree(tree, row) for tree in trees)
            preds.append(delay_obs + resid)
        return sorted(preds)
