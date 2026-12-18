"""Connection risk at CNB. design.md §7.1.

Phase 6. A = leg 1 arrival, D = leg 2 departure, made when A + min_transfer_min <= D.
"""


def delay_dist_at_cnb(train_no, run_state, sched, as_of, model, b1) -> dict:
    raise NotImplementedError("Phase 6")


def p_miss(leg1_dist, leg2_dist, sched1, sched2, params, seed) -> float:
    raise NotImplementedError("Phase 6")


def select_plan_b(leg1_samples, candidates, params) -> dict | None:
    raise NotImplementedError("Phase 6")
