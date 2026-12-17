"""Core domain types shared across Lambdas, replay, dataset builder, and backtest."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

FeedStatus = Literal["OK", "DEGRADED", "DOWN"]
AlertState = Literal["OK", "WATCH", "AT_RISK", "ENDED"]
NotifyKind = Literal["AT_RISK", "BACKUP_CHANGED", "RECOVERED", "MISSED", "LEG1_CANCELLED"]
TransferProfile = Literal["FAST", "STANDARD", "STEP_FREE"]
PMissSource = Literal["RULE", "BASELINE", "MODEL"]


@dataclass
class StopObservation:
    seq: int
    arr_delay_sec: int | None = None
    dep_delay_sec: int | None = None
    arr_actual_ts: int | None = None
    dep_actual_ts: int | None = None
    skipped: bool = False
    platform: str | None = None


@dataclass
class TrainObservation:
    train_key: str
    observed_ts: int
    received_ts: int
    cancelled: bool = False
    stops: list[StopObservation] = field(default_factory=list)


@dataclass
class StopSchedule:
    seq: int
    station_id: str
    stop_id: str
    platform: str | None
    arr_ts: int
    dep_ts: int


@dataclass
class TrainSchedule:
    train_key: str
    service_date: str
    route_id: str
    headsign: str
    stops: list[StopSchedule]

    def stop_by_seq(self, seq: int) -> StopSchedule | None:
        for s in self.stops:
            if s.seq == seq:
                return s
        return None


@dataclass
class TrainState:
    train_key: str
    observed_ts: int = 0
    received_ts: int = 0
    obs_count: int = 0
    cancelled: bool = False
    delay_sec: int | None = None
    ref_seq: int | None = None
    prev_delay_sec: int | None = None
    update_gap_ewma_sec: float = 120.0
    last_passed_seq: int = 0
    pred_arr_delay: dict[int, int] = field(default_factory=dict)
    pred_dep_delay: dict[int, int] = field(default_factory=dict)
    actual_arr_ts: dict[int, int] = field(default_factory=dict)
    actual_dep_ts: dict[int, int] = field(default_factory=dict)
    platform_by_seq: dict[int, str] = field(default_factory=dict)
    skipped_seqs: set[int] = field(default_factory=set)


@dataclass
class StationMeta:
    station_id: str
    name: str
    tz: str
    transfer_p90_default_sec: float
    transfer_p90_by_platform_pair: dict[str, float] = field(default_factory=dict)


@dataclass
class FeedHealth:
    feed_id: str
    status: FeedStatus = "OK"
    consecutive_failures: int = 0
    last_success_ts: int = 0
    last_header_ts: int = 0
    last_header_change_ts: int = 0


@dataclass
class Journey:
    journey_id: str
    user_id: str
    service_date: str
    transfer_profile: TransferProfile
    created_ts: int
    leg1_train_key: str
    leg1_board_seq: int
    leg1_alight_seq: int
    leg1_sched_arr_ts: int
    leg2_train_key: str
    leg2_board_seq: int
    leg2_alight_seq: int
    leg2_sched_dep_ts: int
    leg2_sched_arr_ts: int
    interchange_station_id: str
    dest_station_id: str
    monitor_from_ts: int
    replan_count: int = 0
    alert_state: AlertState = "OK"
    version: int = 1
    last_eval_ts: int = 0
    end_reason: str | None = None
    risk_streak: int = 0
    missed_streak: int = 0
    ok_streak: int = 0
    notify_seq: int = 0
    last_notified_kind: NotifyKind | None = None
    last_notified_ts: int = 0
    last_notified_backup_train_key: str | None = None


@dataclass
class PlanBCandidate:
    train_key: str
    board_seq: int
    alight_seq: int
    sched_dep_ts: int
    sched_arr_ts: int
    est_dep_p50_ts: int
    est_arr_p50_ts: int
    p_make: float
    risky: bool = False
    platform: str | None = None


@dataclass
class RiskAssessment:
    as_of_ts: int
    p_miss: float
    p_miss_source: PMissSource
    tau_sec: float
    slack_p50_sec: float
    leg1_delay_p50_sec: float
    leg1_obs_age_sec: int
    leg1_certain_cancelled: bool
    leg2_certain_missed: bool
    leg2_departed: bool
    backup: PlanBCandidate | None
    wait_sec: float | None
    all_candidates_max_dep_ts: int | None = None


@dataclass
class PolicyDecision:
    proposed_level: str
    next_state: AlertState
    notify_kind: NotifyKind | None = None
    end_reason: str | None = None
    replan_to: PlanBCandidate | None = None
    risk_streak: int = 0
    missed_streak: int = 0
    ok_streak: int = 0
    metadata: dict[str, Any] = field(default_factory=dict)
