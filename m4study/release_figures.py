import argparse
from datetime import date
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from .release_analysis import DEFAULT_OUT, LABELS, ROOT
from .release_study import RULES


WORKLOAD_LABELS = {"kernel": "Kernel replay", "speech": "RNNoise"}
VERDICTS = {
    "producer favors EWMA by a meaningful amount": "Favors EWMA",
    "producer favors Batch 20 by a meaningful amount": "Favors Batch 20",
    "within the practical margin": "Within margin",
    "practical change unresolved": "Unresolved",
    "constant in observed blocks": "Constant",
}


def number(value, signed=False):
    return f"{value:+.2f}" if signed and abs(value) >= .005 else f"{value + 0.0:.2f}"


def cell(value):
    return f"${number(value, signed=True)}$"


def interval(row):
    return f"$[{', '.join(number(v, signed=True) for v in row['interval_pp'])}]$"


def table(path, columns, labels, rows, group_titles=()):
    sep = " & "
    lines = [r"\begingroup", r"\setlength{\tabcolsep}{4.5pt}", rf"\begin{{tabular}}{{{columns}}}",
             r"\toprule", *group_titles, sep.join(labels) + r" \\", r"\midrule"]
    lines.extend(sep.join(row) + r" \\" for row in rows)
    lines += [r"\bottomrule", r"\end{tabular}", r"\endgroup", ""]
    path.write_text("\n".join(lines))


def by_policy(outcomes):
    return {(row["arm"], row["policy"]): row for row in outcomes["policies"]}


def short_date(day):
    return date.fromisoformat(day).strftime("%d %b").lstrip("0")


def draw(summary, images):
    plt.rcParams.update({"font.size": 9, "axes.spines.top": False, "axes.spines.right": False,
                         "font.family": "DejaVu Sans", "pdf.fonttype": 42})
    fig, (left, right) = plt.subplots(1, 2, figsize=(7.0, 3.0), layout="constrained",
                                    gridspec_kw={"width_ratios": [1.05, 1.3]})
    colors = ("#245B95", "#8C3856")
    margin = summary["margin_pp"]
    left.axvspan(-margin, margin, color="#E7F1EC", zorder=0)
    left.axvline(0, color="#343A42", linewidth=.8, linestyle="--", zorder=1)
    marks = []
    labels = []
    n_days = len(summary["dates"])
    low, high = -margin, margin
    for date_index, (day, day_results) in enumerate(summary["outcomes"].items()):
        for workload_index, (workload, name) in enumerate(WORKLOAD_LABELS.items()):
            row = day_results[workload]["interactions"]["ewma_vs_batch20"]
            y = -(date_index * 2 + workload_index)
            estimate = row["effect_pp"]
            lo, hi = row["interval_pp"]
            low, high = min(lo, low, estimate), max(hi, high, estimate)
            left.hlines(y, lo, hi, color=colors[workload_index], linewidth=1.6, zorder=2)
            left.scatter(estimate, y, color=colors[workload_index], s=32, zorder=3)
            marks.append(y)
            labels.append(f"{name}, {short_date(summary['dates'][day])}" if n_days > 1 else name)
    left.set(xlim=(np.floor(low) - 1.5, np.ceil(high) + 1.5), yticks=marks, yticklabels=labels,
             title="Change in the EWMA–Batch 20 gap", xlabel="Producer minus self (percentage points)",
             ylim=(min(marks)-.6, .6))
    left.grid(axis="x", linewidth=.4, alpha=.36, zorder=-1)

    speech = {day: by_policy(outcome["speech"]) for day, outcome in summary["outcomes"].items()}
    if n_days == 1:
        shown = [("1", policy) for policy in ("ewma", "batch5", "batch20", "always_high")]
        ticks = ("EWMA", "Batch 5", "Batch 20", "Always\ninitiated")
    else:
        shown = [(day, policy) for policy in ("ewma", "batch20") for day in speech]
        ticks = [f"{LABELS[policy]}\n{short_date(summary['dates'][day])}" for day, policy in shown]
    x = np.arange(len(shown))
    for index, (arm, label, color) in enumerate((("self", "Self-release", "#AE5532"),
                                                 ("producer", "Producer release", "#245B95"))):
        means = [speech[day][arm, policy]["miss_pp"] for day, policy in shown]
        right.bar(x + (index - .5) * .36, means, width=.35, color=color, label=label, zorder=2)
        for position, value in zip(x + (index - .5) * .36, means, strict=True):
            label_value = f"{value:.2f}" if value < 1 else f"{value:.1f}"
            right.annotate(label_value, (position, value), xytext=(0, 2), textcoords="offset points",
                           ha="center", va="bottom", fontsize=7.2)
    right.set(xlim=(-.48, len(shown)-.52), ylim=(0, 100), title="RNNoise deadline misses",
              ylabel="Missed frames (%)", xticks=x, xticklabels=ticks)
    right.grid(axis="y", linewidth=.4, alpha=.36)
    right.legend(loc="upper right", fontsize=7.4, frameon=False, ncol=2, columnspacing=.8, handlelength=1.)
    fig.savefig(images / "release_effects.pdf", metadata={"CreationDate": None, "ModDate": None})
    plt.close(fig)


def generate(summary, paper):
    generated, images = paper / "generated", paper / "images"
    generated.mkdir(parents=True, exist_ok=True)
    images.mkdir(parents=True, exist_ok=True)
    observation = summary["outcomes"]["1"]
    policy_tables = {day: {workload: by_policy(data) for workload, data in results.items()}
                     for day, results in summary["outcomes"].items()}
    names = policy_tables["1"]
    multiple_days = len(policy_tables) > 1
    headers = ("Policy", "Self", "Producer", "Self", "Producer")
    rows = []
    for day, results in policy_tables.items():
        if multiple_days:
            rows.append((rf"\multicolumn{{5}}{{l}}{{\itshape {short_date(summary['dates'][day])}}}",))
        rows.extend((LABELS[policy], *(number(results[workload][arm, policy]["miss_pp"])
                     for workload in WORKLOAD_LABELS for arm in ("self", "producer"))) for policy in RULES)
    group_head = [r"\multicolumn{1}{c}{}", r"\multicolumn{2}{c}{Kernels}", r"\multicolumn{2}{c}{RNNoise}"]
    table(generated / "release_misses.tex", "@{}lrrrr@{}", headers, rows,
          group_titles=(" & ".join(group_head) + r" \\", r"\cmidrule(lr){2-3}\cmidrule(l){4-5}"))

    rows = []
    for day, workload_data in summary["outcomes"].items():
        for workload, results in workload_data.items():
            inter = results["interactions"]["ewma_vs_batch20"]
            gap = results["gaps"]["ewma_vs_batch20"]
            rows.append((day, WORKLOAD_LABELS[workload], cell(gap["self"]["effect_pp"]),
                         cell(gap["producer"]["effect_pp"]), cell(inter["effect_pp"]), interval(inter),
                         VERDICTS[inter["verdict"]]))
    table(generated / "release_interaction.tex", "@{}clrrrll@{}",
          ("Day", "Workload", "Self gap", "Producer gap", "Change", "97.5\\% interval", "Practical verdict"), rows)

    rows = []
    for day, outcomes in policy_tables.items():
        if multiple_days:
            rows.append((rf"\multicolumn{{6}}{{l}}{{\itshape {short_date(summary['dates'][day])}}}",))
        for workload, results in outcomes.items():
            for label, arm in (("Self", "self"), ("Producer", "producer")):
                row = results[arm, "ewma"]
                values = [number(row[f"{phase}_p95_ms"]) for phase in ("release", "queue", "service", "total")]
                rows.append((WORKLOAD_LABELS[workload], label, *values))
    table(generated / "release_phases.tex", "@{}llrrrr@{}", ("Workload", "Path", "Release", "Queue", "Work", "Total"), rows)

    rows = []
    for day, outcomes in summary["outcomes"].items():
        if multiple_days:
            rows.append((rf"\multicolumn{{4}}{{l}}{{\itshape {short_date(summary['dates'][day])}}}",))
        for workload, results in outcomes.items():
            for label, key in (("EWMA vs. Batch 5", "ewma_vs_batch5"),
                               ("Rolling 20 timing control", "rolling20_vs_rolling_step20")):
                row = results["interactions"][key]
                rows.append((WORKLOAD_LABELS[workload], label, cell(row["effect_pp"]), interval(row)))
    table(generated / "release_secondary.tex", "@{}llrl@{}", ("Workload", "Contrast", "Change", "95\\% interval"), rows)

    fit = summary["fits"]
    values = {
        "ReleaseTrials": f"{summary['total_trials']:,}", "ReleaseJobs": f"{summary['total_jobs']:,}",
        "ReleaseUnfinished": f"{summary['total_unfinished']:,}", "ReleaseDays": str(len(summary["dates"])),
        "ReleaseFirstDate": date.fromisoformat(summary["dates"]["1"]).strftime("%d %B %Y"),
        "AudioInitiated": number(fit["median_frame_cpu_s"]["initiated"] * 1000),
        "AudioBackground": number(fit["median_frame_cpu_s"]["background"] * 1000),
        "AudioStreams": str(fit["speech_busy_streams"]),
    }
    first_cells = [row for results in names.values() for row in results.values()]
    values["ReleaseFirstTrials"] = f"{sum(row['n'] for row in first_cells):,}"
    values["ReleaseFirstJobs"] = f"{sum(row['jobs'] for row in first_cells):,}"
    for kind, data in observation.items():
        name = "Speech" if kind == "speech" else "Kernel"
        i = data["interactions"]["ewma_vs_batch20"]
        values[f"{name}Interaction"] = cell(i["effect_pp"])
        values[f"{name}Interval"] = interval(i)
        values[f"{name}EwmaSelf"] = number(names[kind]["self", "ewma"]["miss_pp"])
        values[f"{name}EwmaProducer"] = number(names[kind]["producer", "ewma"]["miss_pp"])
    if multiple_days:
        values["ReleaseSecondDate"] = date.fromisoformat(summary["dates"]["2"]).strftime("%d %B %Y").lstrip("0")
        for workload, name in (("kernel", "Kernel"), ("speech", "Speech")):
            day_two = summary["outcomes"]["2"][workload]
            effect = day_two["interactions"]["ewma_vs_batch20"]
            values[f"{name}RepeatInteraction"] = cell(effect["effect_pp"])
            values[f"{name}RepeatInterval"] = interval(effect)
            for arm, stage in (("self", "Self"), ("producer", "Producer")):
                row = policy_tables["2"][workload][arm, "ewma"]
                values[f"{name}Repeat{stage}"] = number(row["miss_pp"])
    (generated / "release_numbers.tex").write_text("".join(rf"\newcommand{{\{name}}}{{{value}}}" + "\n"
                                                            for name, value in values.items()))
    if len(summary["dates"]) == 1:
        replica = ("The measured cohort comprises four sessions on one calendar date. "
                   "The protocol also specifies a later-date replication with fresh seeds. "
                   "The intervals below describe the recorded sessions.\n")
    else:
        replica = (r"The later acquisition on \ReleaseSecondDate{} used 48 fresh matched blocks per workload. "
                   r"Both dates used the same acquisition code and the same calibration. "
                   r"Table~\ref{tab:release-int} gives the primary comparisons for each date." "\n")
    (generated / "release_replication.tex").write_text(replica)
    draw(summary, images)


def main():
    parser = argparse.ArgumentParser(description="Build manuscript evidence from the validated release results.")
    parser.add_argument("--summary", type=Path, default=DEFAULT_OUT / "summary.json")
    parser.add_argument("--paper", type=Path, default=ROOT / "report_ieee")
    args = parser.parse_args()
    generate(json.loads(args.summary.read_text()), args.paper)


if __name__ == "__main__":
    main()
