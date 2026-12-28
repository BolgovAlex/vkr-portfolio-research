"""Plot the published two-session wide-control path and exposure to missing marks."""

import matplotlib
matplotlib.use('Agg')
from matplotlib import pyplot as plt, ticker
import pandas as pd

from tools.stage_close.s03 import ROOT


OUT_RUN = ROOT / 'research/stages/s09/wide_1990'


def main():
    daily = pd.read_csv(OUT_RUN / 'daily.csv', parse_dates=['date'])
    daily = daily.loc[daily.lag.eq(2)]
    assert len(daily) == 9286
    fig, (top, bottom) = plt.subplots(2, 1, sharex=True, figsize=(10.8, 5.9),
                                     gridspec_kw={'height_ratios': [2, 1]}, layout='constrained')
    top.plot(daily.date, daily.nav, color='#235789', label='Последняя доступная оценка')
    top.plot(daily.date, daily.stress_nav, color='#be542d', label='Нулевая оценка при пропуске')
    top.set_yscale('log')
    top.yaxis.set_major_formatter(ticker.FuncFormatter(lambda amount, _: f'{amount / 1000:,.0f}'))
    top.set_ylabel('Стоимость, тыс. USD (лог. шкала)')
    top.legend(frameon=False, loc='upper left')
    top.set_title('Равные веса, 1990-2026')
    bottom.fill_between(daily.date, daily.stale / daily.nav, color='#be542d', alpha=.26)
    bottom.yaxis.set_major_formatter(ticker.PercentFormatter(xmax=1, decimals=0))
    bottom.set_ylim(0, .5)
    bottom.set_xlim(daily.date.iloc[0], daily.date.iloc[-1])
    bottom.set_ylabel('Доля без свежей цены')
    for axis in (top, bottom):
        axis.spines[['top', 'right']].set_visible(False)
        axis.grid(axis='y', alpha=.25)
        axis.axvline(pd.Timestamp('2022-01-01'), color='#60646c', lw=.8, ls='--')
    fig.savefig(OUT_RUN / 'valuation_sensitivity.png', dpi=160)


if __name__ == '__main__':
    main()
