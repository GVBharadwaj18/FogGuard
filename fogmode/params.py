"""Single-source parameter loader for model/params.json."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

DEFAULT_PARAMS_PATH = Path(__file__).resolve().parents[1] / "model" / "params.json"


@lru_cache(maxsize=4)
def load_params(path: str | Path | None = None) -> dict[str, Any]:
    target = Path(path) if path is not None else DEFAULT_PARAMS_PATH
    with open(target, "r", encoding="utf-8") as f:
        return json.load(f)
