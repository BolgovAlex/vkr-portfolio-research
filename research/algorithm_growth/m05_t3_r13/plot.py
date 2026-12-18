"""Построить рисунок защиты из проверяемых figure_data.json."""
import argparse
from fractions import Fraction
import io
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import FuncFormatter, MaxNLocator


INK = "#182B44"
MUTED = "#53657A"
GRID = "#DCE4ED"
TEAL = "#007D79"
LIMIT = "#A14835"


def annotation(axes, labels, key, point, offset=(0, 0), align="left", **styles):
    text = axes.annotate(labels[key], point, xytext=offset, textcoords="offset points",
                         ha=align, va="center", annotation_clip=False, **styles)
    text.set_gid(key)


def style(axes, xlabel):
    axes.set_axisbelow(True)
    axes.xaxis.set_major_locator(MaxNLocator(6))
    axes.xaxis.set_major_formatter(FuncFormatter(lambda x, _pos: f"{x:,.0f}".replace(",", " ")))
    axes.xaxis.grid(True, color=GRID, linewidth=0.8)
    axes.tick_params(axis="both", length=0, pad=8, labelcolor=MUTED, labelsize=10)
    for name in ("left", "right", "top"):
        axes.spines[name].set_visible(False)
    axes.spines["bottom"].set_color(GRID)
    axes.set_xlabel(xlabel, labelpad=11, color=MUTED, fontsize=11)


def draw(data):
    plt.rcParams.update({
        "font.family": "DejaVu Sans", "text.color": INK,
        "axes.titlesize": 14, "axes.titleweight": "bold",
        "svg.fonttype": "none", "svg.hashsalt": "m05-t3-r13",
    })
    fig, axes = plt.subplots(1, 2, figsize=(13.2, 5.35), gridspec_kw={"width_ratios": [1, 1.27]})
    fig.subplots_adjust(left=0.105, right=0.975, bottom=0.19, top=0.79, wspace=0.39)
    fig.text(0.055, 0.94, "Допуск и разность годового риска", fontsize=22, weight="bold")
    fig.text(0.055, 0.89, "Три календаря разработки  /  полное списание прав T2", fontsize=11, color=MUTED)
    panels = data["numeric_labels"]

    left, right = axes
    limit = float(Fraction(data["limit_usd"]))
    left.set_title("Худшая потеря по методу", loc="left", pad=18)
    left.axvline(limit, color=LIMIT, linestyle=(0, (4, 3)), linewidth=1.6, zorder=3)
    annotation(left, panels, "limit-value", (limit, -0.56), offset=(-7, 0), align="right",
               color=LIMIT, fontsize=10, fontweight="bold")
    for pos, entry in enumerate(data["losses"]):
        value = float(Fraction(entry["usd"]))
        left.barh(pos, value, height=0.38, color=TEAL if entry["method"] == "kelly" else INK)
        annotation(left, panels, "loss-" + entry["method"], (value, pos),
                   offset=(-8, 0), align="right", color="white", fontsize=11, fontweight="bold")
    left.set_yticks(range(len(data["losses"])), [entry["label"] for entry in data["losses"]])
    left.set_ylim(len(data["losses"]) - 0.35, -0.78)
    left.set_xlim(0, limit * 1.07)
    style(left, "Потеря, USD")

    right.set_title("Келли минус Марковиц", loc="left", pad=18)
    right.axvline(0, color=MUTED, linewidth=1.25, zorder=2)
    palette = {"A": "#486689", "B": "#28516E", "C": TEAL}
    for pos, entry in enumerate(data["differences"]):
        low, high = map(lambda value: float(Fraction(value)), (entry["minimum"], entry["maximum"]))
        color = palette[entry["calendar"]]
        right.hlines(pos, low, high, color=color, linewidth=2.8)
        right.scatter((low, high), (pos, pos), s=33, color=color, zorder=3)
        annotation(right, panels, "low-" + entry["id"], (low, pos), offset=(-7, 0),
                   align="right", color=INK, fontsize=9.5)
        annotation(right, panels, "high-" + entry["id"], (high, pos), offset=(7, 0),
                   color=INK, fontsize=9.5)
    right.set_yticks(range(len(data["differences"])), [entry["label"] for entry in data["differences"]])
    right.set_ylim(len(data["differences"]) - 0.45, -0.55)
    upper = max(float(Fraction(entry["maximum"])) for entry in data["differences"])
    right.set_xlim(-upper * 0.035, upper * 1.18)
    style(right, f"Разность VaR{data['confidence_percent']}, USD")
    fig.text(0.055, 0.055, "Справа показаны крайние значения по q и общей ошибке цены", color=MUTED, fontsize=10)
    return fig


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("data", type=Path)
    cli.add_argument("output", type=Path)
    cli.add_argument("--preview", type=Path)
    args = cli.parse_args()
    figure = draw(json.loads(args.data.read_bytes()))
    svg = io.BytesIO()
    figure.savefig(svg, format="svg", metadata={"Date": None, "Creator": f"Matplotlib {matplotlib.__version__}"})
    args.output.write_bytes(b"\n".join(line.rstrip() for line in svg.getvalue().splitlines()) + b"\n")
    if args.preview:
        figure.savefig(args.preview, dpi=145)
