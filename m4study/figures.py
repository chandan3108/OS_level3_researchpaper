import json
import csv
import os
import tempfile
from pathlib import Path

os.environ.setdefault("MPLCONFIGDIR", str(Path(tempfile.gettempdir()) / "m4-study-mpl"))
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.patches import FancyBboxPatch

from .analyze import ENERGY, MISSES, RESULTS, ROOT
from .model import lit_data

PAPER = ROOT / "report_ieee"
FIGURES = PAPER / "images"
GENERATED = PAPER / "generated"
COLORS = ("#156b62", "#ad6137", "#48628e", "#8c4357")
LABELS = {
    "ewma": "EWMA", "batch5": "Batch 5", "batch20": "Batch 20",
    "rolling20": "Rolling 20", "family5": "Family Batch 5",
    "frozen": "Frozen", "always_high": "Always initiated",
}
SCENARIOS = {"steady": "Steady", "shift": "Common shift", "noise": "Noise", "opposing": "Opposing"}
PROFILES = {
    "legacy": "Original low/high",
    "spillover": "Spillover, slopes",
    "spillover_energy": "Spillover, energy/time",
    "background": "Background, slopes",
    "background_energy": "Background, energy/time",
    "no_separation": "Equal service and power",
}
COSTS = {"zero": "Zero", "historical": "Historical"}

plt.rcParams.update({
    "font.family": "DejaVu Sans", "font.size": 8,
    "axes.spines.top": False, "axes.spines.right": False,
    "pdf.fonttype": 42, "axes.labelpad": 4,
})


def save(fig, name):
    fig.savefig(FIGURES / (name + ".pdf"), bbox_inches="tight", pad_inches=.018,
                metadata={"CreationDate": None, "ModDate": None})
    fig.savefig(FIGURES / (name + ".png"), bbox_inches="tight", pad_inches=.04, dpi=195)
    plt.close(fig)


def workflow():
    fig, ax = plt.subplots(figsize=(4.05, 2.55))
    ax.set(xlim=(0, 4.05), ylim=(0, 2.55))
    ax.axis("off")
    for x, y, w, h, label, color in (
        (.08, 1.85, 1.54, .49, "Published M4-family\nmeasurements", "#e1eee8"),
        (2.02, 1.85, 1.85, .49, "Isolated M4 Air fit\nCPU time and power", "#f3e6db"),
        (.08, .94, 1.54, .51, "Public-profile\nsimulation", "#e1eee8"),
        (2.02, .94, 1.85, .51, "Held-out forecast\nsame policy and inputs", "#f3e6db"),
        (2.02, .10, 1.85, .50, "Matched native runs\njob logs and CPU telemetry", "#e5e9f1"),
    ):
        patch = FancyBboxPatch((x, y), w, h, boxstyle="round,pad=.035,rounding_size=.05",
                               facecolor=color, edgecolor="#57676a", linewidth=.75)
        ax.add_patch(patch)
        ax.text(x+w/2, y+h/2, label, ha="center", va="center", color="#172e36", fontsize=8)
    for start, end in (((.85, 1.84), (.85, 1.48)), ((2.945, 1.84), (2.945, 1.48)),
                       ((2.945, .64), (2.945, .90))):
        ax.annotate("", xy=end, xytext=start,
                    arrowprops={"arrowstyle": "->", "linewidth": .8, "color": "#526269"})
    ax.text(1.91, .74, "Compare prediction with measurement", ha="right", va="center", fontsize=6.9)
    save(fig, "workflow")


def sensitivity(rows):
    fig, axes = plt.subplots(1, 2, figsize=(7.05, 2.55), sharey=True, layout="constrained")
    ratios = np.linspace(0, 1, 70)
    subset = {p: [r for r in rows if r["baseline"] == p] for p in ("batch5", "batch20")}
    all_z = []
    for group in subset.values():
        x = np.array([float(r["background_rate"]) for r in group])
        a = np.array([float(r["delta_low_per_w"]) for r in group])
        b = np.array([float(r["delta_high"]) for r in group])
        all_z.append((x, b[None, :] + ratios[:, None] * a[None, :]))
    limit = max(.025, max(abs(z).max() for _, z in all_z))
    for ax, (baseline, group), (x, z) in zip(axes, subset.items(), all_z):
        mesh = ax.pcolormesh(x, ratios, z, cmap="RdBu_r", vmin=-limit, vmax=limit,
                             shading="nearest", rasterized=True)
        ax.plot(x, x, color="#39434c", ls="--", linewidth=.8)
        misses = np.array([float(r["miss_delta"]) for r in group])
        ax.scatter(x[misses > 1e-9], np.full(sum(misses > 1e-9), .965), marker="v",
                   s=9, color="#161b26", label="More EWMA misses")
        ax.set(xlabel="Background service / initiated service", title=f"EWMA minus {LABELS[baseline]}",
               xlim=(.12, 1.0), ylim=(0, 1))
    axes[0].set_ylabel("Background / initiated incremental power")
    axes[1].legend(loc="lower left", fontsize=6.4, frameon=True)
    fig.colorbar(mesh, ax=axes, label="Modeled difference (mJ/released job)", pad=.02, shrink=.89)
    save(fig, "rate_power_sensitivity")


def paired_effects(summary):
    effects = [x for x in summary["native_effects"] if x["target"] == "ewma"]
    fig, axes = plt.subplots(1, 2, figsize=(7.05, 3.05), sharey=True, layout="constrained")
    labels = list(SCENARIOS)
    for ax, metric in zip(axes, (ENERGY, MISSES)):
        ax.axvline(0, color="#77858b", lw=.8, ls="--")
        for i, (base, color, marker) in enumerate(zip(("batch5", "batch20"), COLORS, ("o", "s"))):
            for row in (x for x in effects if x["metric"] == metric and x["baseline"] == base):
                y = labels.index(row["scenario"]) + (-.12 if i == 0 else .12)
                mu, lo, hi = (row[key] for key in ("delta", "ci_low", "ci_high"))
                if lo is not None:
                    ax.hlines(y, lo, hi, color=color, linewidth=1)
                ax.scatter(mu, y, marker=marker, s=22, color=color, zorder=2)
                ax.scatter(row["predicted_delta"], y, marker=marker, s=23,
                           facecolors="white", edgecolors=color, zorder=1.6)
        ax.set_yticks(range(len(labels)), [SCENARIOS[s] for s in labels])
        ax.set_ylim(3.5, -.5)
        ax.set_xlabel("CPU energy (mJ/released job)" if metric == ENERGY else "Deadline misses (percentage points)")
        ax.grid(axis="x", alpha=.2)
    axes[0].scatter([], [], color=COLORS[0], label="Batch 5")
    axes[0].scatter([], [], color=COLORS[1], marker="s", label="Batch 20")
    axes[1].scatter([], [], facecolor="white", edgecolor="#444444", label="Model forecast")
    axes[0].legend(loc="lower left", fontsize=6.7)
    axes[1].legend(loc="lower left", fontsize=6.7)
    save(fig, "paired_m4_effects")


def fit_figure(summary):
    fig, ax = plt.subplots(figsize=(4.0, 2.35), layout="constrained")
    groups = summary["heldout"]
    positions = np.arange(len(groups))
    for i, (field, color, label) in enumerate(zip(
        ("cpu_abs_pct", "wall_abs_pct", "energy_abs_pct"), COLORS,
        ("Thread CPU time", "Elapsed time", "CPU energy")
    )):
        ax.bar(positions + (i-1)*.23, [g[field] for g in groups], width=.21, color=color, label=label)
    ax.set_xticks(positions, [g["family"].capitalize()+"\n"+g["mode"].capitalize() for g in groups])
    ax.set_ylabel("Mean absolute error (%)")
    ax.legend(fontsize=6.7, loc="upper left")
    ax.grid(axis="y", alpha=.2)
    save(fig, "heldout_fit")


def transfer_scatter():
    with (RESULTS / "matched_forecasts.csv").open() as stream:
        rows = [r for r in csv.DictReader(stream) if r["cost"] == "zero"]
    fig, axes = plt.subplots(2, 1, figsize=(3.65, 4.1), layout="constrained")
    for ax, left, right, label in (
        (axes[0], "actual_mj_per_job", "predicted_mj_per_job", "CPU energy (mJ/job)"),
        (axes[1], "actual_miss", "predicted_miss", "Deadline misses (%)"),
    ):
        upper = max(max(float(r[key]) for key in (left,right)) for r in rows) * 1.03
        ax.plot([0, upper], [0, upper], color="#526269", lw=.7, ls="--")
        for (scenario, title), color in zip(SCENARIOS.items(), COLORS):
            selected = [r for r in rows if r["scenario"] == scenario]
            ax.scatter([float(r[left]) for r in selected], [float(r[right]) for r in selected],
                       alpha=.58, color=color, s=13, label=title, linewidth=0)
        ax.set(xlim=(0, upper), ylim=(0, upper), xlabel="Observed " + label,
               ylabel="Forecast " + label)
    axes[1].legend(loc="upper left", fontsize=6.5)
    save(fig, "forecast_scatter")


def number_macros(summary):
    primary = {
        (r["baseline"],r["metric"]): r for r in summary["native_effects"]
        if r["target"] == "ewma" and r["scenario"] == "shift"
    }
    meta = summary["experiment"]["environment"]
    values = {
        "MacOSBuild": f"{meta['macos']} ({meta['build']})",
        "NativeTrialCount": summary["active_native_trials"],
        "PublicTrialCount": f"{summary['public_evaluations']:,}",
        "SamplerCount": f"{summary['power']['samples']:,}",
        "ReceiptResidual": f"{summary['power']['abs_alignment_residual_ms_p95']:.1f}",
        "IntBgRate": f"{summary['local_profile']['rate']['integer']['background']:.3f}",
        "MemBgRate": f"{summary['local_profile']['rate']['memory']['background']:.3f}",
        "IdleFitPower": f"{summary['local_profile']['idle_w']:.2f}",
        "EnergyMAE": f"{summary['forecast_errors']['zero']['energy_offset']:.2f}",
        "MissMAE": f"{summary['forecast_errors']['zero']['miss_offset']:.2f}",
    }
    for code, word in (("batch5", "Five"), ("batch20", "Twenty")):
        for metric, field in ((ENERGY,"Energy"),(MISSES,"Miss")):
            r = primary[code,metric]
            values[f"Vs{word}{field}"] = f"{r['delta']:+.2f}"
            values[f"Vs{word}{field}Model"] = f"{r['predicted_delta']:+.2f}"
    (GENERATED/"numbers.tex").write_text("".join(
        rf"\newcommand{{\{key}}}{{{val}}}"+"\n" for key,val in values.items()
    ))


def table(name, columns, header, rows):
    body = [r"\begingroup", r"\setlength{\tabcolsep}{4pt}",
            rf"\begin{{tabular}}{{{columns}}}", r"\toprule",
            header + r"\\", r"\midrule"]
    body.extend(" & ".join(str(v) for v in row) + r"\\" for row in rows)
    body += [r"\bottomrule", r"\end{tabular}", r"\endgroup"]
    (GENERATED/(name+".tex")).write_text("\n".join(body)+"\n")


def tables(summary):
    anchors = lit_data()["sources"]["oakley_power"]["workloads"]
    public_rows = []
    for key, word in (("scalar_fp","Scalar FP"),("neon","NEON")):
        a = anchors[key]
        public_rows.append([word,f"{a['p_time_s']}/{a['e_time_s']}",
                            f"{a['p_time_s']/a['e_time_s']:.3f}", f"{a['p_increment_w']:.2f}/{a['e_increment_w']:.2f}",
                            f"{a['p_energy_j']:.1f}/{a['e_energy_j']:.1f}"])
    table("public_inputs", "@{}lrrrr@{}",
          r"Kernel & $t_H/t_L$ (s)& $r_L$ & Slope (W) & Work (J)", public_rows)

    fit = []
    for family, modes in summary["fit_details"].items():
        for mode, r in modes.items():
            fit.append([family.capitalize(), mode.capitalize(), f"{r['seconds_per_unit']*1e9:.2f}",
                        f"{summary['local_profile']['rate'][family][mode]:.3f}", f"{r['raw_increment_w']:+.2f}",
                        f"{r['increment_w']:.2f}"])
    table("native_fit", "@{}llrrrr@{}",
          r"Kernel & Class & ns/unit & Rate & Raw W & Used W", fit)

    trial_rows = []
    for p in LABELS:
        r = next(x for x in summary["native_rows"] if x["scenario"] == "shift" and x["policy"] == p)
        trial_rows.append([LABELS[p], f"{r['energy']:.2f}", f"{r['miss']:.2f}", f"{r['p95_ms']:.1f}",
                           f"{r['background_work_pct']:.1f}", f"{r['zero_miss']}/{r['n']}"])
    table("native_primary", "@{}lrrrrr@{}",
          r"Method & mJ/job & Miss (\%) & P95 ms & Low (\%) & Zero", trial_rows)

    paired_rows = []
    for baseline in ("batch5","batch20"):
        for metric in (ENERGY,MISSES):
            r = next(x for x in summary["native_effects"] if x["scenario"]=="shift"
                     and x["target"]=="ewma" and x["baseline"]==baseline and x["metric"]==metric)
            ci = (f"[{r['ci_low']:+.2f}, {r['ci_high']:+.2f}]" if r["ci_low"] is not None else "constant")
            paired_rows.append([LABELS[baseline], "mJ/job" if metric == ENERGY else "pp",
                                f"{r['delta']:+.2f}", ci, f"{r['neg']}/{r['pos']}/{r['tied']}", f"{r['holm']:.3f}"])
    table("primary_tests", "@{}llrlrr@{}", r"Baseline & Unit & Effect & 95\% interval & $-/+/=$ & $p_H$", paired_rows)

    public = []
    for name, label in PROFILES.items():
        pairs = [r for r in summary["public_effects"] if r["profile"]==name and r["cost"]=="zero"
                 and r["scenario"]=="shift" and r["target"]=="ewma"]
        formatted = [f"{next(r['delta'] for r in pairs if r['baseline']==k and r['metric']==m):+.3f}"
                     for k in ("batch5","batch20") for m in (ENERGY,MISSES)]
        public.append([label, *formatted])
    table("public_effects", "@{}lrrrr@{}",
          r"Profile & \multicolumn{2}{c}{vs. Batch 5} & \multicolumn{2}{c}{vs. Batch 20}\\"
          r" & mJ/job & pp & mJ/job & pp", public)


def main():
    data = json.loads((RESULTS/"summary.json").read_text())
    GENERATED.mkdir(parents=True, exist_ok=True)
    FIGURES.mkdir(parents=True, exist_ok=True)
    with (RESULTS/"sensitivity_surface.csv").open() as f:
        rows = list(csv.DictReader(f))
    number_macros(data)
    tables(data)
    workflow()
    sensitivity(rows)
    paired_effects(data)
    fit_figure(data)
    transfer_scatter()


if __name__ == "__main__":
    main()
