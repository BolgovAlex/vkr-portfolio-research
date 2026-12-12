"""Derive the results table and a diagnostic on actual post-execution positions."""
import csv
from datetime import date
from decimal import Decimal as D, localcontext
import gzip
from io import StringIO
import json
import sys

from .baseline import G, LIMIT, persist, verify
from .inputs import A, BLEND, HERE, YEAR, encode, fixed, read, sha


def export(rows):
    out = StringIO()
    writer = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue().encode('utf-8-sig')


def post_fill_risk(study, name, bps, sessions):
    # Diagnostic only. Freeze the last available law, with no new decision or fee.
    for day, state in sessions.items():
        signal = date.fromisoformat(state['signal'])
        held = state['positions']
        ids, probs, returns, _ = A.nominal.state_scenarios(study[signal], name, held)
        nav = D(state['nav_usd'])
        marks = state['nominal_position_marks_usd']
        exposure = [(ids.index(k), D(q)*D(marks[k])) for k, q in held.items()]
        assert sum(v for _, v in exposure) == D(state['marked_positions_usd'])
        assert (sum(D(state[k]) for k in ('settled_cash_usd','unsettled_sales_usd',
                                          'dividend_receivables_usd','marked_positions_usd')) == nav)
        values = [nav + sum(v*D(str(row[i])) for i, v in exposure) for row in returns]
        weights = [D(str(p)) for p in probs]
        moment = G.diagnostic.envelope_moment(values, nav, weights, G.POWER)
        prob = sum(w for w, v in zip(weights, values, strict=True) if v < nav*(1-G.policy.LOSS_LIMIT))/sum(weights)
        yield dict(forecast=name, bps=bps, signal=signal, session=day, fills=state['fills'],
                   nav_usd=nav, settled_usd=state['settled_cash_usd'], unsettled_usd=state['unsettled_sales_usd'],
                   dividends_due_usd=state['dividend_receivables_usd'], equity_share=state['equity_share'],
                   drawdown=state['drawdown'], holding_moment=moment, loss_probability=prob,
                   above_moment_limit=int(moment > LIMIT), above_probability_limit=int(prob > G.policy.ALPHA))


def tables(check):
    result, other = read(HERE/'result.json'), read(HERE/'validation.json')
    assert other['result_sha256'] == sha(HERE/'result.json')
    ranks = read(YEAR.BASE_RANKS)['signals'] | read(YEAR.FULL_HISTORY)['signals']
    study, _ = BLEND.middle_study(YEAR.scenario_inputs(), ranks)
    rows, states = [], []
    for name in BLEND.POLICIES:
        for b in fixed.BPS:
            row = result['grid'][str(b)]['rows'][name]
            cost = other['books'][name]['checks'][str(b)]
            (filename, digest), = row['trace'].items()
            assert sha(HERE/filename) == digest
            with gzip.open(HERE/filename) as stream:
                raw = json.load(stream)
            after = list(post_fill_risk(study, name, b, raw['account']['execution_sessions']))
            assert len(after) == 12
            states.extend(after)
            a, s = row['audit'], row['summary']
            rows.append(dict(forecast=name, bps=b, terminal_nav_usd=s['terminal_nav_usd'],
                net_log_bp=row['net_log_bp'], delta_log_bp=row['delta_log_bp'], delta_usd=row['delta_usd'],
                fees_usd=s['commissions_usd'], slippage_usd=row['slippage_usd'], costs_usd=row['costs_usd'],
                traded_usd=a['traded_notional_usd'], turnover_pct=D(str(s['traded_notional_over_mean_nav']))*100,
                max_drawdown_pct=D(a['maximum_drawdown'])*100, max_selected_moment=row['max_selected_moment'],
                max_loss_probability=row['max_selected_probability'], max_post_hold_moment=max(r['holding_moment'] for r in after),
                **row['risk_counts'], fallback_count=row['fallback_count'], changes=len(row['submitted_changes']),
                fills=a['checked_fills'], refusals=sum(a['refusals'].values()), stop=a['stop'] or 'none',
                checked_marks=a['checked_sessions'], nav_error_usd=a['maximum_nav_error_usd'],
                fixed_local_delta_usd=cost['fixed_local_fill_delta_usd'], residual_usd=cost['sequential_minus_fixed_usd']))
    persist('metrics.csv', export(rows), check)
    persist('post_execution.csv', export(states), check)
    checks = dict(books=len(rows), marks=sum(i['checked_marks'] for i in rows),
                  executions=sum(i['fills'] for i in rows), execution_dates=len(states),
                  post_moment_breaches=sum(i['above_moment_limit'] for i in states),
                  post_probability_breaches=sum(i['above_probability_limit'] for i in states),
                  sha256={k:sha(HERE/k) for k in ('result.json','validation.json','metrics.csv','post_execution.csv','tables.py')})
    persist('tables.json', encode(checks), check)
    print(checks)


if __name__ == '__main__':
    verify()
    with localcontext() as ctx:
        ctx.prec = 50
        tables('--check' in sys.argv)
