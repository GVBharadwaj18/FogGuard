import test from "node:test";
import assert from "node:assert/strict";
import { addDays, clock, leg1Options, leg2Match, leg2Options } from "./rules.js";

const data = {
  min_slack_min: 10, max_slack_min: 360,
  trains: [
    { train_no: "12312", cnb_arr_min: 2265, cnb_dep_min: 2275, run_dates: ["2026-01-21"] }, // reaches CNB 13:45 next day
    { train_no: "12488", cnb_arr_min: 850, cnb_dep_min: 855, run_dates: ["2026-01-22"] },   // leaves CNB 14:15
    { train_no: "99999", cnb_arr_min: null, cnb_dep_min: 900, run_dates: ["2026-01-22"] },   // starts at CNB
    { train_no: "11111", cnb_arr_min: 700, cnb_dep_min: null, run_dates: ["2026-01-21"] },   // ends at CNB
  ],
};

test("dates and clock times", () => {
  assert.equal(addDays("2026-01-31", 1), "2026-02-01");
  assert.equal(addDays("2026-02-01", -2), "2026-01-30");
  assert.deepEqual(clock(2265), { time: "13:45", day: 1 });
  assert.deepEqual(clock(855), { time: "14:15", day: 0 });
});

test("leg 1 must arrive at CNB and run that date", () => {
  assert.deepEqual(leg1Options(data, "2026-01-21").map((t) => t.train_no), ["11111", "12312"]);
  assert.deepEqual(leg1Options(data, "2026-01-22").map((t) => t.train_no), ["12488"]);
  assert.deepEqual(leg1Options(data, "2026-01-23"), []);
});

test("leg 2 is matched across midnight like the API (the demo journey S3)", () => {
  const [l1, l2, startsHere, endsHere] = data.trains;
  assert.deepEqual(leg2Match(data, l1, l2, "2026-01-21"), { d2: "2026-01-22", slack: 30 });
  assert.equal(leg2Match(data, l1, l1, "2026-01-21"), null);       // same train
  assert.equal(leg2Match(data, l1, endsHere, "2026-01-21"), null); // doesn't depart CNB
  assert.equal(leg2Match(data, l1, startsHere, "2026-01-21").slack, 75);
  assert.deepEqual(leg2Options(data, l1, "2026-01-21").map((o) => o.t.train_no), ["12488", "99999"]);
});

test("slack outside 10 min - 6 h is refused", () => {
  const l1 = { train_no: "A", cnb_arr_min: 600 };
  const near = { train_no: "B", cnb_dep_min: 605, run_dates: ["2026-01-21"] };
  const far = { train_no: "C", cnb_dep_min: 961, run_dates: ["2026-01-21"] };
  const edge = { train_no: "D", cnb_dep_min: 960, run_dates: ["2026-01-21"] };
  assert.equal(leg2Match(data, l1, near, "2026-01-21"), null);
  assert.equal(leg2Match(data, l1, far, "2026-01-21"), null);
  assert.equal(leg2Match(data, l1, edge, "2026-01-21").slack, 360);
});
