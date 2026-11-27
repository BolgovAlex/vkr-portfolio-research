"""Локальный повтор одного исторического сигнала М08 на ядре S02/S04/S07/S08."""

import argparse
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_DOWN, localcontext
from hashlib import sha256
import json
import math
from pathlib import Path
import re
from unittest.mock import patch

import pandas as pd
from threadpoolctl import threadpool_limits

from tools.s09 import m03_wide_development as wide, wide_2020_risk_gate as gate
from tools.stage_close.s03 import ROOT, file_info, load_json


METHODS = ('markowitz', 'kelly')
ANNUAL_HORIZON = 252
SUPPORTED_HORIZONS = (ANNUAL_HORIZON, 756, 1260)
SUPPORTED_CURRENCIES = ('USD', 'EUR')
FX_REFERENCE = ROOT / 'research/completion/m08/ecb_usd_eur.json'
TICKER = re.compile(r'[A-Z0-9][A-Z0-9.\-]{0,14}')
LABELS = {'markowitz': 'Марковиц', 'kelly': 'Келли'}
GATE_PASSED = 'passed_design_and_independent_checks'
BOOK_STATUSES = {
    'conditional_fixed_target_passed': 'Условная проверка выполнена',
    'cash_only': 'Счет остался в деньгах',
    'no_position_executed': 'Заявки остались без исполнения',
    'no_supported_order_batch_reduce_only': 'Допустимый пакет не найден',
    'independent_check_failed_reduce_only': 'Пакет не прошел независимую проверку',
    'achieved_fixed_target_risk_failed': 'Риск после исполнения превысил ограничения',
}


def number(text):
    try:
        value = Decimal(text)
    except InvalidOperation as error:
        raise argparse.ArgumentTypeError('Укажите число') from error
    if not value.is_finite() or not math.isfinite(float(value)):
        raise argparse.ArgumentTypeError('Укажите конечное число')
    return value


def positive_capital(text):
    value = number(text)
    _, digits, exponent = value.as_tuple()
    if value <= 0 or (exponent < -2 and any(digits[exponent + 2:])):
        raise argparse.ArgumentTypeError('Укажите положительный капитал с точностью до цента')
    return value


def selected_tickers(text):
    if not text.strip():
        return ()
    symbols = tuple(symbol.upper() for symbol in re.split(r'[,\s]+', text.strip()))
    if not all(TICKER.fullmatch(symbol) for symbol in symbols):
        raise argparse.ArgumentTypeError('Укажите тикеры через пробел или запятую')
    distinct = tuple(sorted(set(symbols)))
    if len(distinct) < 2:
        raise argparse.ArgumentTypeError('Укажите не менее двух разных тикеров или оставьте поле пустым')
    return distinct


def book_result(run, day, raw_weights, symbols):
    trace, audit, reconciled, decisions = run
    summary, batches, fills, _ = trace
    decision = decisions.get(day)
    submitted, gate_report = decision if decision is not None else ({}, {})
    achieved = gate_report.get('after_trade')
    quantities = {} if achieved is None else achieved['positions']
    if summary['unknown'] is not None or achieved is None:
        status = 'execution_incomplete'
    elif gate_report['status'] != GATE_PASSED:
        status = gate_report['status']
    elif not achieved['fixed_target_passed']:
        status = 'achieved_fixed_target_risk_failed'
    elif not quantities:
        status = 'cash_only' if not any(batch[2] for batch in batches) else 'no_position_executed'
    else:
        status = 'conditional_fixed_target_passed'
    used = set(raw_weights) | {key for key, value in submitted.items() if value > Decimal('1e-10')} | set(quantities)
    positions = [
        {'security_id': key, 'ticker': symbols[key], 'raw_target_weight': raw_weights.get(key, 0.),
         'submitted_target_weight': None if decision is None else str(submitted.get(key, 0)),
         'achieved_shares': None if achieved is None else int(Decimal(quantities.get(key, 0))),
         'achieved_weight': None if achieved is None else achieved['weights'].get(key, 0.)}
        for key in sorted(used, key=lambda value: (symbols[value], value))
    ]
    mark = reconciled[-1] if reconciled else None
    amounts = ('nav_usd', 'settled_cash_usd', 'marked_positions_usd', 'unsettled_sales_usd',
               'dividend_receivables_usd')
    candidate = gate_report.get('independent_candidate_before_fallback') or {}
    failures = {state: values for state, values in candidate.items()
                if state != 'no_fills' and not values['passes_fixed_target_profile']}
    return {
        'status': status, 'gate_status': gate_report.get('status'), 'stop': summary['unknown'],
        'gate_fraction': gate_report.get('submitted_fraction'), 'gate_trials': gate_report.get('design_grid'),
        'failed_independent_candidate_states': failures,
        'positions': positions,
        'order_count': sum(len(batch[2]) for batch in batches), 'fill_count': len(fills),
        'execution_refusals': summary['refusals'], 'fees_usd': audit['fees_usd'],
        'last_valuation': None if mark is None else {
            'date': mark['date'].isoformat(), **{key: str(mark[key]) for key in amounts}
        },
        'conditional_fixed_target_risk': None if achieved is None else achieved['independent_risk'],
        'annual_adaptive_policy_var': {'status': 'not_calculated_for_this_account'},
        'max_reconciliation_error_usd': audit['maximum_nav_error_usd'],
        'trace_sha256': {'orders': gate.ledger_hash(batches), 'fills': gate.ledger_hash(fills),
                         'daily_marks': gate.ledger_hash(reconciled)},
    }


def calculate(day, capital, profile_name, max_loss, *, horizon_sessions=ANNUAL_HORIZON, currency='USD', tickers=()):
    report = {'signal_date': day.isoformat(), 'capital_usd': str(capital), 'currency': 'USD',
              'universe': 'S02/S04 common US equities', 'profile': profile_name}
    if not isinstance(horizon_sessions, int) or horizon_sessions not in SUPPORTED_HORIZONS:
        return {**report, 'status': 'unsupported_horizon', 'requested_horizon_sessions': horizon_sessions,
                'supported_horizon_sessions': list(SUPPORTED_HORIZONS)}
    if currency not in SUPPORTED_CURRENCIES:
        return {**report, 'status': 'unsupported_currency'}
    try:
        return calculate_in_release(report, day, capital, profile_name, max_loss, horizon_sessions, currency, tickers)
    except FileNotFoundError as error:
        missing = Path(error.filename or str(error))
        label = missing.relative_to(ROOT).as_posix() if missing.is_relative_to(ROOT) else missing.name
        return {**report, 'status': 'missing_input_artifacts', 'missing_input_artifact': label,
                'requested_horizon_sessions': horizon_sessions}


def calculate_in_release(report, day, capital, profile_name, max_loss, horizon_sessions, currency, tickers):
    released = load_json(gate.OUT)['signal_coverage']
    if report['signal_date'] not in released:
        return {**report, 'status': 'signal_outside_supported_release', 'supported_dates': list(released)}
    if currency == 'EUR':
        rate = load_json(FX_REFERENCE)['usd_per_eur'].get(report['signal_date'])
        if rate is None:
            return {**report, 'status': 'missing_exchange_rate'}
        with localcontext() as context:
            context.prec = len(capital.as_tuple().digits) + max(capital.adjusted(), 0) + 8
            converted = (capital * Decimal(rate)).quantize(Decimal('0.01'), rounding=ROUND_DOWN)
        report.update(capital_usd=str(converted), capital_input={
            'amount': str(capital), 'currency': currency, 'usd_per_eur': rate,
            'rate_date': report['signal_date'],
        })
        capital = converted
    protocol = load_json(gate.PROTOCOL)
    replay_plan = load_json(gate.replay.PROTOCOL)
    s04_path, config_path, rule_path = (ROOT / replay_plan[key] for key in ('s04_protocol', 'path_protocol', 's06_protocol'))
    settings, config, rule = (load_json(path) for path in (s04_path, config_path, rule_path))
    if (config['sessions_per_year'] != ANNUAL_HORIZON or horizon_sessions % config['block_sessions']
            or rule['horizon_sessions'] != config['block_sessions']):
        return {**report, 'status': 'incompatible_horizon_protocol', 'requested_horizon_sessions': horizon_sessions}
    profile = {**config['profiles'][profile_name]}
    default_pct = Decimal(str(profile['annual_loss_limit'])) * 100
    limit_pct = default_pct if max_loss is None else max_loss
    if not 0 <= limit_pct <= default_pct:
        return {**report, 'status': 'loss_limit_outside_profile', 'min_loss_pct': '0',
                'max_loss_pct': str(default_pct), 'requested_loss_pct': str(limit_pct)}
    profile['annual_loss_limit'] = float(limit_pct / 100)
    end = date.fromisoformat(protocol['last_session'])
    source, windows = gate.shared_inputs(settings, rule, end)
    if day not in windows or not windows[day][0]:
        return {**report, 'status': 'missing_signal_history', 'expected_signal_history_sessions': rule['historical_sessions']}
    if len(windows[day][1]) != rule['historical_sessions']:
        return {**report, 'status': 'missing_signal_history', 'expected_signal_history_sessions': rule['historical_sessions'],
                'available_signal_history_sessions': len(windows[day][1])}
    signal = source[2][day]
    symbols = signal.set_index('security_id')['source_symbol'].to_dict()
    window = windows[day]
    if tickers:
        names, history = window
        positions = []
        unavailable = []
        for ticker in tickers:
            matches = [index for index, key in enumerate(names) if symbols[key].upper() == ticker]
            if len(matches) == 1:
                positions.extend(matches)
            else:
                unavailable.append(ticker)
        if unavailable or len(set(positions)) < 2:
            return {**report, 'status': 'unavailable_universe', 'unavailable_tickers': unavailable}
        columns = sorted(set(positions))
        window = (tuple(names[index] for index in columns), history[:, columns])
        report['selected_tickers'] = list(tickers)
    execution = pd.Timestamp(signal.next_scheduled_session.iloc[0]).date()
    if execution not in source[3] or execution > end:
        return {**report, 'status': 'missing_execution_session', 'execution_date': execution.isoformat()}
    marks, events, _, clocks, *rest = source
    tape = (marks, events, {day: signal}, {d: clock for d, clock in clocks.items() if day <= d <= execution}, *rest)
    account_settings = {**settings, 'initial_capital_usd': str(capital), 'first_session': day.isoformat(),
                        'last_session': execution.isoformat(), 'last_signal': day.isoformat()}
    ordinal = list(windows).index(day)
    selection_seed = protocol['selection_seed'] + ordinal
    evaluation_seed = protocol['evaluation_seed'] + 100 * ordinal

    with localcontext() as context, threadpool_limits(limits=1):
        context.prec = 40
        design = gate.design_for(window, rule, config, selection_seed)
        names, history, law, covariance, targets, _, draw_hash = design
        books = {}
        held_states = {}
        with patch.object(gate, 'ORIGIN', day):
            for method in METHODS:
                run = gate.ledger_case(method, tape, account_settings, lambda _: design, lambda _: evaluation_seed,
                                       protocol['grid'], config, profile)
                raw = {key: float(weight) for key, weight in zip(names, targets[method], strict=True) if weight > 1e-10}
                books[method] = book_result(run, day, raw, symbols)
                if horizon_sessions != ANNUAL_HORIZON and books[method]['status'] != 'execution_incomplete':
                    held_states[method] = run[3][day][1]['after_trade']
        if horizon_sessions != ANNUAL_HORIZON:
            extended = wide.active_independent_assess(
                names, history, law, covariance, held_states, profile,
                {**config, 'sessions_per_year': horizon_sessions}, evaluation_seed,
            ) if held_states else {}
            for method, book in books.items():
                book['annual_gate_fixed_target_risk'] = book['conditional_fixed_target_risk']
                book['conditional_fixed_target_risk'] = extended.get(method)

    receipts = (gate.PROTOCOL, gate.OUT, s04_path, config_path, rule_path, gate.released.MANIFEST, Path(gate.__file__))
    report.update({
        'status': 'execution_incomplete' if any(book['status'] == 'execution_incomplete' for book in books.values())
        else 'calculated',
        'execution_date': execution.isoformat(), 'eligible_securities': len(names),
        'coverage': 'single_signal_development_conditional_close',
        'fee_bps_per_side': settings['commission_bps_per_side'], 'limit_band': settings['limit_band'],
        'risk': {'horizon_sessions': horizon_sessions, 'var_confidence': profile['var_confidence'],
                 'annual_loss_limit_pct': str(limit_pct), 'scope': 'fixed_achieved_positions_after_costs',
                 'drawdown_limit': profile['drawdown_limit'], 'annual_volatility_limit': profile['annual_volatility_limit'],
                 'max_equity_weight': config['max_equity_fraction'], 'max_single_weight': config['max_name_fraction'],
                 'selection_paths': config['selection_paths'], 'evaluation_paths': config['evaluation_paths'],
                 'selection_seed': selection_seed, 'evaluation_seed': evaluation_seed,
                 'selection_draws_sha256': draw_hash},
        'source_receipts': [file_info(path) for path in receipts],
        'adapter_sha256': sha256(Path(__file__).read_bytes()).hexdigest(),
        'books': books,
    })
    if horizon_sessions != ANNUAL_HORIZON:
        report['risk'].update(gate_horizon_sessions=ANNUAL_HORIZON, historical_sessions=len(history),
                              block_sessions=config['block_sessions'], scenario_blocks=horizon_sessions // config['block_sessions'],
                              horizon_model='joint_historical_blocks_with_replacement')
        report['source_receipts'].extend(file_info(Path(module.__file__)) for module in (wide, gate.replay.s06_paths))
    if currency == 'EUR':
        report['source_receipts'].append(file_info(FX_REFERENCE))
    if report['status'] == 'calculated':
        report['run_id'] = 'm08-' + gate.ledger_hash(report)[:20]
    return report


def print_summary(report):
    if report['status'] != 'calculated':
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return
    risk = report['risk']
    print(f"{report['run_id']} | {report['signal_date']} → {report['execution_date']}")
    print(f"{report['capital_usd']} USD | {report['eligible_securities']} выпусков | "
          f"комиссия {report['fee_bps_per_side']} б.п. за сторону")
    print(f"VaR {risk['var_confidence']:.0%} | фиксированные позиции после исполнения "
          f"на {risk['horizon_sessions']} модельных сессиях")
    print(f"Предел {risk['annual_loss_limit_pct']}% относится к годовой проверке заявок")
    if risk['horizon_sessions'] != ANNUAL_HORIZON:
        print(f"Сценарные блоки с возвращением | {risk['historical_sessions']} исторических сессий для розыгрыша")
    for name, book in report['books'].items():
        mark = book['last_valuation']
        summary = book['conditional_fixed_target_risk']
        print(f"\n{LABELS[name]} | {BOOK_STATUSES[book['status']]} | {book['fill_count']} исполнений")
        print(f"Деньги {Decimal(mark['settled_cash_usd']):,.2f} USD | "
              f"NAV {Decimal(mark['nav_usd']):,.2f} USD | комиссии {Decimal(book['fees_usd']):,.2f} USD")
        if summary and 'var' in summary:
            print(f"VaR {summary['var'] + 0.:.2%} | односторонняя верхняя граница 95% "
                  f"{summary['var_upper_95'] + 0.:.2%}")
        rejected = book['failed_independent_candidate_states'].get('all_fills')
        if rejected and 'var' in rejected:
            print(f"Отклоненный пакет при полном исполнении | ES {rejected['expected_shortfall']:.2%} | "
                  f"верхняя граница VaR {rejected['var_upper_95']:.2%}")
        print(f"{'Тикер':<9} {'Цель':>9} {'После фильтра':>14} {'Акций':>7} {'Доля':>9}")
        for row in book['positions']:
            print(f"{row['ticker']:<9} {row['raw_target_weight']:>9.2%} "
                  f"{Decimal(row['submitted_target_weight']):>14.2%} "
                  f"{row['achieved_shares']:>7} {row['achieved_weight']:>9.2%}")
    print('\nГодовой VaR адаптивной стратегии для этого счета не рассчитывался')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--date', type=date.fromisoformat, required=True, help='дата сигнала YYYY-MM-DD')
    parser.add_argument('--capital', type=positive_capital, required=True, help='стартовые деньги в выбранной валюте')
    parser.add_argument('--currency', choices=SUPPORTED_CURRENCIES, default='USD')
    parser.add_argument('--tickers', type=selected_tickers, default=(), help='тикеры из выпуска через запятую')
    parser.add_argument('--profile', choices=('moderate', 'conservative'), required=True)
    parser.add_argument('--max-loss-pct', type=number, help='ужесточить допустимый VaR в процентах')
    parser.add_argument('--horizon-sessions', type=int, default=ANNUAL_HORIZON,
                        help='срок риска фиксированной позиции, модельные сессии: 252, 756 или 1260')
    parser.add_argument('--json', action='store_true', help='вывести машинный отчет')
    args = parser.parse_args()
    report = calculate(args.date, args.capital, args.profile, args.max_loss_pct, horizon_sessions=args.horizon_sessions,
                       currency=args.currency, tickers=args.tickers)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
    else:
        print_summary(report)
    return 0 if report['status'] == 'calculated' else 2


if __name__ == '__main__':
    raise SystemExit(main())
