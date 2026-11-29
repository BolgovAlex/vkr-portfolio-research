"""Изолированный запуск штатного расчета для веб-интерфейса М08."""

import argparse
from contextlib import redirect_stdout
from datetime import date
from hashlib import sha256
import json
from pathlib import Path
import sys
from unittest.mock import patch


APP = Path(__file__).resolve().parent
REPOSITORY = next((root for root in APP.parents if (root / 'tools/s09/m08.py').is_file()), None)
if REPOSITORY is not None:
    sys.path.insert(0, str(REPOSITORY))
    from tools.s09 import m08
else:
    sys.path.insert(0, str(APP.parents[1] / 'vkr_next_2026-11-25' / 'app'))
    import m08


VERSION = 1
HORIZONS = tuple(getattr(m08, 'SUPPORTED_HORIZONS', (252,)))
PROFILE_NAMES = ('moderate', 'conservative')
DEFAULTS = {'date': '2019-12-31', 'capital': '100000', 'profile': 'moderate', 'max_loss': '', 'horizon': '252',
            'currency': 'USD', 'tickers': ''}
INTERFACE_FILES = ('server.py', 'worker.py', 'jobs.py', 'views.py', 'template.html', 'style.css', 'app.js')


def document(value, *, canonical=False):
    if canonical:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
    return (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + '\n').encode()


def digest(record):
    return sha256(document(record, canonical=True)).hexdigest()


def arguments(values):
    try:
        day = date.fromisoformat(values['date'])
    except ValueError as error:
        raise ValueError('Укажите дату сигнала') from error
    profile = values['profile']
    if profile not in PROFILE_NAMES:
        raise ValueError('Выберите известный профиль риска')
    try:
        horizon = int(values['horizon'])
    except ValueError as error:
        raise ValueError('Горизонт должен быть целым числом торговых сессий') from error
    capital = m08.positive_capital(values['capital'])
    max_loss = m08.number(values['max_loss']) if values['max_loss'] else None
    currency = values.get('currency', 'USD')
    text = values.get('tickers', '')
    tickers = m08.selected_tickers(text) if text.strip() else ()
    return day, capital, profile, max_loss, horizon, currency, tickers


def evaluate(values, progress_path=None):
    try:
        day, capital, profile, max_loss, horizon, currency, tickers = arguments(values)
    except (argparse.ArgumentTypeError, ValueError) as error:
        return {'failure': 'refused', 'message': str(error)}
    if horizon not in HORIZONS:
        return {'report': {'status': 'unsupported_horizon', 'requested_horizon_sessions': horizon,
                           'supported_horizon_sessions': HORIZONS}}

    orders = {}
    original = m08.book_result

    def preserve_orders(run, signal_day, raw_weights, symbols):
        summary, batches, _, _ = run[0]
        orders[summary['policy']] = [
            {'security_id': key, 'ticker': symbols[key], 'shares': int(quantity), 'limit_price_usd': str(limit)}
            for _, _, batch in batches for key, quantity, limit in batch
        ]
        result = original(run, signal_day, raw_weights, symbols)
        if progress_path is not None:
            next_progress = progress_path.with_suffix('.tmp')
            next_progress.write_text(str(len(orders)))
            next_progress.replace(progress_path)
        return result

    try:
        with patch.object(m08, 'book_result', preserve_orders):
            kwargs = {'horizon_sessions': horizon} if horizon != 252 else {}
            if currency != 'USD':
                kwargs['currency'] = currency
            if tickers:
                kwargs['tickers'] = tickers
            report = m08.calculate(day, capital, profile, max_loss, **kwargs)
    except FileNotFoundError as error:
        name = Path(error.filename).name if error.filename else 'входной файл'
        return {'report': {'status': 'missing_input_file', 'file': name, 'signal_date': day.isoformat()}}
    if report['status'] != 'calculated':
        return {'report': report}
    core_horizon = report['risk']['horizon_sessions']
    assert core_horizon == horizon
    record = {'schema_version': VERSION, 'core': report, 'submitted_orders': orders,
              'interface_sha256': {name: sha256((APP / name).read_bytes()).hexdigest() for name in INTERFACE_FILES}}
    checksum = digest(record)
    key = f"{report['run_id']}-{checksum[:12]}"
    return {'record': {**record, 'record_sha256': checksum, 'record_id': key}}


if __name__ == '__main__':
    values = json.load(sys.stdin)
    progress_path = Path(sys.argv[1]) if len(sys.argv) == 2 else None
    with redirect_stdout(sys.stderr):
        result = evaluate(values, progress_path)
    sys.stdout.buffer.write(document(result))
