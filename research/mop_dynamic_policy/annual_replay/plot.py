"""Draw the two portfolio controls directly from their accepted receipts."""

import argparse
import json
from datetime import date
from fractions import Fraction
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import numpy as np


HERE = Path(__file__).resolve().parent
MOP = HERE.parent


def load(name):
    return json.loads((MOP / name).read_text(encoding='utf-8'))


def draw(output):
    books = load('nominal_backtest/result.json')['branches']
    sensitivity = load('nominal_backtest/slippage_sensitivity/result.json')['branch']
    annual = load('annual_replay/result.json')
    colors = ('#46576c', '#20558e', '#137061')
    labels = ('Келли, история', 'Келли, бустинг', 'Бустинг + риск, 10 б.п.')
    fig, (daily, paths) = plt.subplots(2, 1, figsize=(7.1, 5.3), layout='constrained')
    fig.patch.set_facecolor('white')
    for ax in (daily, paths):
        ax.grid(axis='y', color='#d7dee6', linewidth=0.65)
        ax.set_axisbelow(True)
        ax.spines[['right', 'top']].set_visible(False)
        ax.spines[['left', 'bottom']].set_color('#a0aab6')
        ax.tick_params(labelsize=8, length=3, color='#8a99a8')
        ax.axhline(0, color='#738193', linewidth=0.75)
        ax.set_ylabel('Доходность, %', fontsize=9)
    for book, label, color, line in zip((books['historical_standard'], books['boosted_standard'], sensitivity),
                                        labels, colors, ('--', '-', '-.'), strict=True):
        marks = book['daily']
        days = [date.fromisoformat(row['date']) for row in marks]
        values = [float(row['nav_usd']) / 1000 - 100 for row in marks]
        daily.plot(days, values, label=label, color=color, linewidth=1.6, linestyle=line)
    daily.set_title('Условный номинальный счет 2020', loc='left', fontsize=11, fontweight='semibold')
    daily.set_xticks(mdates.date2num([date(2020, month, 1) for month in (1, 4, 7, 10)] + [date(2020, 12, 31)]),
                     ['янв.', 'апр.', 'июль', 'окт.', '31 дек.'])
    daily.legend(ncol=3, loc='upper left', frameon=False, fontsize=8, columnspacing=1.1)
    daily.set_ylim(top=24)
    regimes = tuple(annual['market_weights'])
    outcomes = (
        [annual['books'][key]['historical_standard'] for key in regimes],
        [annual['books'][key]['boosted_standard'] for key in regimes],
        [annual['price_objective_10bp']['books'][key]['boosted_risk_10bp'] for key in regimes],
    )
    for offset, group, color in zip((-0.23, 0, 0.23), outcomes, colors, strict=True):
        values = [-float(Fraction(item['terminal_loss_usd'])) / 1000 for item in group]
        paths.bar(np.arange(len(regimes)) + offset, values, width=0.21, color=color)
    paths.set_title('Терминальный результат на трех общих годовых траекториях', loc='left', fontsize=11, fontweight='semibold')
    paths.set_xticks(range(len(regimes)), [f"{key} (вес {annual['market_weights'][key]})" for key in regimes])
    paths.set_xlabel('Траектория М04', fontsize=9)
    fig.savefig(output, dpi=210, metadata={'Title': 'Портфельные политики на счете и годовых траекториях'})
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=HERE / 'portfolio_outcomes.png')
    draw(parser.parse_args().output)


if __name__ == '__main__':
    main()
