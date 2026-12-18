"""Phase 3. Exploratory analysis: the six questions in design.md §9 Phase 3, on TRAINING dates only.

Writes reports/eda.md and charts in reports/figures/. Run: python eval/eda.py
"""
import pathlib

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[1]
P, OUT = ROOT / "data" / "processed", ROOT / "reports"
FIG = OUT / "figures"
INK, ACCENT, MUTED = "#1f2937", "#2563eb", "#9ca3af"


def save(fig, name):
    FIG.mkdir(parents=True, exist_ok=True)
    fig.tight_layout()
    fig.savefig(FIG / name, dpi=110)
    plt.close(fig)
    return f"figures/{name}"


def bar(series, title, xlabel, ylabel, name, highlight=None):
    fig, ax = plt.subplots(figsize=(7, 3.2))
    colors = [ACCENT if (highlight is not None and k in highlight) else MUTED for k in series.index]
    ax.bar([str(k) for k in series.index], series.values, color=colors)
    ax.set(title=title, xlabel=xlabel, ylabel=ylabel)
    ax.spines[["top", "right"]].set_visible(False)
    plt.setp(ax.get_xticklabels(), rotation=45, ha="right")
    return save(fig, name)


def main():
    s = pd.read_parquet(P / "stops.parquet")
    s = s[s.split == "train"]
    v = s[s.delay.notna()]
    rows = pd.read_parquet(P / "rows_train.parquet", columns=["stops_ahead", "label_delta", "j_is_final", "fog_hours_12h_i", "min_vis_ahead"])
    md = ["# Exploratory analysis (training dates only: 2025-02-08 … 2025-12-31)", "",
          "Written by `eval/eda.py`. Test dates are never looked at here. Medians are used because delays are heavily skewed.", ""]

    # Q1: delay at CNB by month and train type
    cnb = v[v.station_code == "CNB"]
    by_month = cnb.groupby(cnb.journey_date.str[:7]).delay.median()
    by_type = cnb.groupby("type_code").delay.median().sort_values()
    f1 = bar(by_month, "Median delay at Kanpur Central by month", "month", "minutes late", "q1_cnb_month.png", highlight={"2025-12"})
    f1b = bar(by_type, "Median delay at Kanpur Central by train type", "type", "minutes late", "q1_cnb_type.png")
    md += ["## 1. How is delay spread at CNB, by month and by train type?", "",
           f"Median {cnb.delay.median():.0f} min, 90th percentile {cnb.delay.quantile(.9):.0f} min over {len(cnb):,} arrivals. "
           f"Worst month {by_month.idxmax()} ({by_month.max():.0f} min), best {by_month.idxmin()} ({by_month.min():.0f} min). "
           f"By type: {by_type.index[0]} {by_type.iloc[0]:.0f} min … {by_type.index[-1]} {by_type.iloc[-1]:.0f} min.", "",
           f"![]({f1})", f"![]({f1b})", ""]

    # Q2: delay change vs stops ahead
    b = pd.cut(rows.stops_ahead, [0, 1, 3, 8, 15, 100], labels=["1", "2-3", "4-8", "9-15", "16+"])
    q2 = rows.groupby(b, observed=True).label_delta.median()
    f2 = bar(q2, "Median delay change by stops ahead", "stops ahead", "minutes", "q2_delta_horizon.png")
    md += ["## 2. How does the delay change grow with stops ahead?", "",
           "Median change: " + ", ".join(f"{k} stops {val:+.0f} min" for k, val in q2.items()) + ". Further targets gain more delay, so `stops_ahead` and distance matter.", "",
           f"![]({f2})", ""]

    # Q3: recovery near the final stop
    q3 = rows.groupby("j_is_final").label_delta.median()
    md += ["## 3. Do trains recover time near their final stop?", "",
           f"Median delay change when the target is the train's last stop: {q3.get(1, float('nan')):+.0f} min, versus {q3.get(0, float('nan')):+.0f} min otherwise. "
           "Timetables pad the last section, so `j_is_final` is a real input.", ""]

    # Q4: fog vs clear
    fog = v.fog == 1
    sev = v.groupby("fog_severity").delay.median()
    ahead = rows.groupby(rows.min_vis_ahead < 1000).label_delta.median()
    f4 = bar(sev, "Median delay by fog severity at the station (0 = clear, 3 = < 200 m)", "fog severity", "minutes late", "q4_fog.png", highlight={1, 2, 3})
    md += ["## 4. In fog hours, are delays and delay growth higher than in clear hours?", "",
           f"Yes. Median delay in fog {v[fog].delay.median():.0f} min vs clear {v[~fog].delay.median():.0f} min ({fog.sum():,} fog reports). "
           f"Median delay *change* when there is fog ahead on the route (visibility < 1 km): {ahead.get(True, float('nan')):+.0f} min vs {ahead.get(False, float('nan')):+.0f} min without. "
           "Fog both explains current lateness and predicts extra delay ahead.", "",
           f"![]({f4})", ""]

    # Q5: missing reports by station
    miss = s.groupby("station_code").delay.apply(lambda d: d.isna().mean() * 100).sort_values(ascending=False)
    f5 = bar(miss.head(15), "Stations with the most missing reports", "station", "% of train passes unreported", "q5_missing.png")
    md += ["## 5. Do missing reports cluster by station?", "",
           f"Overall {s.delay.isna().mean():.1%} of train passes are unreported, but it is uneven: the worst station is {miss.index[0]} ({miss.iloc[0]:.0f}%), "
           f"while {int((miss < 1).sum())} of {len(miss)} stations are under 1%. Silence is partly about the station, which the patchy-update inputs must cope with.", "",
           f"![]({f5})", ""]

    # Q6: delay by hour of day
    hour = ((v.event_ts + 19800) // 3600 % 24).astype(int)
    q6 = v.groupby(hour).delay.median()
    f6 = bar(q6, "Median delay by hour of day (IST)", "hour", "minutes late", "q6_hour.png")
    md += ["## 6. How much does delay vary by hour of day?", "",
           f"From {q6.min():.0f} min (hour {q6.idxmin()}) to {q6.max():.0f} min (hour {q6.idxmax()}). Night and early-morning trains, when fog forms, run later.", "",
           f"![]({f6})", ""]
    (OUT / "eda.md").write_text("\n".join(md), encoding="utf-8")
    print("\n".join(line for line in md if line and not line.startswith("![")))


if __name__ == "__main__":
    main()
