"""Alert policy: OK / AT_RISK / ENDED and the emails AT_RISK, RECOVERED, MISSED. design.md §7.2.

Phase 6.
"""


def apply_policy(journey, assessment, as_of, params) -> tuple[dict, str | None]:
    raise NotImplementedError("Phase 6")
