"""Render risk and cap curves for the main Kelly comparison in the manuscript."""

from fractions import Fraction as Q
import gzip
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")

from matplotlib import pyplot as plt
from curves import maximum


HERE = Path(__file__).resolve().parent
result = json.loads(gzip.decompress((HERE / "result.json.gz").read_bytes()))
styles = {
    "independent": ("Независимость", "#587192", ":"),
    "first_sign": ("Знак первой доходности", "#167260", "-"),
    "full_path": ("Полный путь", "#9d3e2e", "--"),
}

plt.rcParams.update({
    "font.family": "DejaVu Sans",
    "font.size": 10,
    "axes.spines.top": False,
    "axes.spines.right": False,
    "axes.labelpad": 7,
    "axes.titlepad": 10,
})
fig, (risk_axis, share_axis) = plt.subplots(2, 1, figsize=(7.1, 5.7), sharex=True)
fig.subplots_adjust(left=0.16, right=0.97, top=0.83, bottom=0.13, hspace=0.51)
fig.suptitle("Келли при серии отказов и уценке остатков 20%", y=0.975, fontsize=14)

for name, (label, color, line) in styles.items():
    by_calendar = [
        tuple((Q(q), Q(risk)) for q, risk in row["upper"])
        for key, row in result["risk_rows"].items()
        if key.endswith(f"/kelly/60/1/5/{name}/series")
    ]
    curve = maximum(by_calendar)
    risk_axis.plot([100*float(q) for q, _ in curve], [100*float(risk) for _, risk in curve],
                   color=color, linestyle=line, linewidth=1.8, label=label)
    grid = result["decisions_full_grid"][f"kelly/1/5/{name}/series"]
    for left, right, row in grid["on_open_intervals"]:
        share_axis.plot([100*float(Q(left)), 100*float(Q(right))], [row["selected_all_pct"]]*2,
                        color=color, linestyle=line, linewidth=2)
    for q, row in grid["at_q"]:
        share_axis.scatter(100*float(Q(q)), row["selected_all_pct"], color=color, s=14, zorder=3)

risk_axis.axhline(1, color="#555a60", linewidth=1, linestyle=(0, (5, 3)))
risk_axis.text(1, 1.3, "Лимит 1%", color="#555a60", fontsize=9)
risk_axis.set_title("Вероятность потери выше $10 000 при потолке доли 60%", loc="left")
risk_axis.set_ylabel("Верхняя вероятность, %")
risk_axis.set_ylim(0, 14)
share_axis.set_title("Наибольший допустимый потолок на трех календарях", loc="left")
share_axis.set_ylabel("Целевая доля, %")
share_axis.set_yticks([0, 20, 40, 60, 80])
share_axis.set_ylim(0, 90)
share_axis.set_xlim(0, 100)
share_axis.set_xlabel("Сценарный вес серии отказов q, %")

for axis in (risk_axis, share_axis):
    axis.grid(axis="y", color="#e1e4e6", linewidth=0.8)
    axis.set_axisbelow(True)
fig.legend(*risk_axis.get_legend_handles_labels(), loc="upper center", bbox_to_anchor=(0.54, 0.928),
           ncol=3, frameon=False, handlelength=2.3, columnspacing=1.2)
fig.savefig(HERE / "kelly_information.png", dpi=180, facecolor="white", metadata={"Software": "Matplotlib"})
