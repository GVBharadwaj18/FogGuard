"""Sampling from q10/q50/q90 and stable seeds. design.md §7.1.

Phase 6. Seeds use sha256, never Python's hash() (it changes every run).
"""


def seed_from(*parts) -> int:
    raise NotImplementedError("Phase 6")


def sample(q10, q50, q90, n, seed, lo=-120, hi=1440) -> list[float]:
    raise NotImplementedError("Phase 6")
