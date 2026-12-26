"""Точные условные границы оценки открытых прав на 28 февраля"""

import csv
from fractions import Fraction
import hashlib
import io
from pathlib import Path

PRIOR = 'research/hq_reviews/r34/results/terra_b/output/prior.csv'
BOOKS = 'research/hq_reviews/r35/inputs/books.csv'
DEPENDENCIES = 'research/hq_reviews/r35/inputs/dependencies.csv'
BETWEEN = 'research/hq_reviews/r37/inputs/between.csv'
INPUT_PINS = {
    PRIOR: 'caaa166d629aab38b652b79a4255a151a4687a1454656d55db41b9bb2ad72c08',
    BOOKS: '4828c79979cae9e84f54c5a4ea67dedd23f0592627fd6ecd9cb565d50ebf95a9',
    DEPENDENCIES: '6fbebd1f65acaed3687bb1a0d04996998c868ffb9203524ab55218726866cef4',
    BETWEEN: '4e1de28844a2e22b70d7ed797a6629ee29b5dba9f94658625aa81cecf1f19e90',
}
MODELS = ('H', 'B', 'M')
PAIRS = (('H', 'B'), ('H', 'M'), ('B', 'M'))
FE = ('CUSIP.337932107', '2020-02-06')


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def parse_csv(raw):
    reader = csv.DictReader(io.StringIO(raw.decode('utf-8'), newline=''), strict=True)
    require(reader.fieldnames and len(set(reader.fieldnames)) == len(reader.fieldnames), 'invalid_csv_header')
    rows = list(reader)
    require(all(None not in row and None not in row.values() for row in rows), 'invalid_csv_record')
    return rows


def money(value):
    if value is None or value in ('', 'UNKNOWN'):
        return None
    require(type(value) is str and value.strip() == value, 'invalid_money')
    try:
        result = Fraction(value)
    except (ValueError, ZeroDivisionError) as error:
        raise ValueError('invalid_money') from error
    require(result >= 0, 'negative_money')
    return result


def text(value):
    """Точная запись суммы без округления"""
    if value is None:
        return 'UNKNOWN'
    value = Fraction(value)
    denominator = value.denominator
    twos = fives = 0
    while denominator % 2 == 0:
        denominator //= 2
        twos += 1
    while denominator % 5 == 0:
        denominator //= 5
        fives += 1
    if denominator != 1:
        return str(value)
    places = max(twos, fives)
    scaled = abs(value.numerator) * (10 ** places // value.denominator)
    sign = '-' if value < 0 else ''
    if not places:
        return sign + str(scaled)
    whole, fractional = divmod(scaled, 10 ** places)
    return (sign + str(whole) + '.' + str(fractional).zfill(places)).rstrip('0').rstrip('.')


def signs(lower, upper):
    values = []
    if lower < 0:
        values.append('NEGATIVE')
    if lower <= 0 <= upper:
        values.append('ZERO')
    if upper > 0:
        values.append('POSITIVE')
    return '|'.join(values)


def _indexed(rows, name):
    out = {}
    for row in rows:
        model = row['model']
        require(model in MODELS and model not in out, 'duplicate_or_invalid_' + name)
        out[model] = row
    require(set(out) == set(MODELS), 'incomplete_' + name)
    return out


def bound(books, amounts, events, left, right, scope, coupling):
    """Границы одной разности и рациональные свидетели для заданных данных"""
    require((left, right) in PAIRS and scope in ('FE_ONLY', 'ALL_EVENTS')
            and coupling in ('COMMON_BY_EVENT', 'INDEPENDENT_BY_BOOK'), 'invalid_bound_request')
    pair = left + '-' + right
    range_id = '|'.join((pair, scope, coupling))
    selected = [event for event in events if scope == 'ALL_EVENTS' or event['key'] == FE]
    require(selected and (scope != 'FE_ONLY' or len(selected) == 1), 'missing_scope_event')
    left_nav, right_nav = books[left]['nav'], books[right]['nav']
    base = None if left_nav is None or right_nav is None else left_nav - right_nav
    missing = [(model, event['key']) for event in selected for model in (left, right)
               if amounts.get((model, event['key'])) is None]
    if base is None or missing:
        return (dict(range_id=range_id, pair=pair, scope=scope, coupling=coupling, status='UNKNOWN',
                     reason='missing_nav_or_selected_amount',
                     baseline_usd=text(base), lower_usd='UNKNOWN', upper_usd='UNKNOWN', possible_signs='UNKNOWN',
                     can_equal='UNKNOWN', lower_witness='UNKNOWN', upper_witness='UNKNOWN', equal_witness='UNKNOWN'), [])
    variables = []
    for event in events:
        key = event['key']
        active = event in selected
        if coupling == 'COMMON_BY_EVENT':
            slope = amounts[(right, key)] - amounts[(left, key)] if active else Fraction(0)
            variables.append((event, 'ALL', active, slope))
        else:
            for model in MODELS:
                slope = Fraction(0)
                if active and model == left:
                    slope = -amounts[(left, key)]
                elif active and model == right:
                    slope = amounts[(right, key)]
                variables.append((event, model, active, slope))
    lower_coefficients = [Fraction(int(slope < 0)) for _, _, _, slope in variables]
    upper_coefficients = [Fraction(int(slope > 0)) for _, _, _, slope in variables]
    lower = base + sum((c * v[3] for c, v in zip(lower_coefficients, variables)), Fraction(0))
    upper = base + sum((c * v[3] for c, v in zip(upper_coefficients, variables)), Fraction(0))
    require(lower <= upper, 'invalid_bound_order')
    targets = [('LOWER', lower_coefficients), ('UPPER', upper_coefficients)]
    if lower <= 0 <= upper:
        if lower == upper:
            equal_coefficients = lower_coefficients
        else:
            weight = -lower / (upper - lower)
            equal_coefficients = [(1 - weight) * lo + weight * hi
                                  for lo, hi in zip(lower_coefficients, upper_coefficients)]
        targets.append(('EQUAL', equal_coefficients))
    witnesses = []
    for target, coefficients in targets:
        total = base + sum((c * v[3] for c, v in zip(coefficients, variables)), Fraction(0))
        expected = lower if target == 'LOWER' else upper if target == 'UPPER' else Fraction(0)
        require(total == expected and all(0 <= c <= 1 for c in coefficients), 'witness_mismatch')
        for (event, model, active, slope), coefficient in zip(variables, coefficients):
            key = event['key']
            contribution = ('NOT_IN_SCOPE' if not active else 'NOT_IN_PAIR'
                            if model not in ('ALL', left, right) else text(coefficient * slope))
            witnesses.append(dict(range_id=range_id, target=target, pair=pair, scope=scope, coupling=coupling,
                                  security_id=key[0], origin=key[1], symbol=event['symbol'],
                                  planned_date=event['planned_date'], coefficient_model=model,
                                  coefficient=str(coefficient), amount_H_usd=text(amounts.get(('H', key))),
                                  amount_B_usd=text(amounts.get(('B', key))),
                                  amount_M_usd=text(amounts.get(('M', key))), contribution_usd=contribution,
                                  achieved_difference_usd=text(total)))
    result = dict(range_id=range_id, pair=pair, scope=scope, coupling=coupling, status='PASS',
                  reason='conditional_arithmetic_only',
                  baseline_usd=text(base), lower_usd=text(lower), upper_usd=text(upper),
                  possible_signs=signs(lower, upper), can_equal='YES' if lower <= 0 <= upper else 'NO',
                  lower_witness=range_id + '|LOWER', upper_witness=range_id + '|UPPER',
                  equal_witness=range_id + '|EQUAL' if lower <= 0 <= upper else 'NOT_APPLICABLE')
    return result, witnesses


def analyze(books, amounts, events):
    """Чистый расчет, UNKNOWN не подставляется нулем"""
    decomposition = []
    for model in MODELS:
        nav, equity, cash = (books[model][name] for name in ('nav', 'equity', 'cash'))
        values = [amounts.get((model, event['key'])) for event in events]
        total = None if any(v is None for v in values) else sum(values, Fraction(0))
        reconstructed = None if total is None or equity is None or cash is None else equity + cash + total
        residual = None if nav is None or reconstructed is None else nav - reconstructed
        status = 'UNKNOWN' if residual is None else 'PASS' if residual == 0 else 'STOP'
        decomposition.append(dict(model=model, nav_usd=text(nav), equity_usd=text(equity), cash_usd=text(cash),
                                  open_rights_usd=text(total), reconstructed_nav_usd=text(reconstructed),
                                  residual_usd=text(residual), identity_status=status))
    statuses = {row['model']: row['identity_status'] for row in decomposition}
    ranges, witnesses = [], []
    for left, right in PAIRS:
        for scope in ('FE_ONLY', 'ALL_EVENTS'):
            for coupling in ('COMMON_BY_EVENT', 'INDEPENDENT_BY_BOOK'):
                if statuses[left] == 'STOP' or statuses[right] == 'STOP':
                    pair = left + '-' + right
                    range_id = '|'.join((pair, scope, coupling))
                    nav_left, nav_right = books[left]['nav'], books[right]['nav']
                    base = None if nav_left is None or nav_right is None else nav_left - nav_right
                    result = dict(range_id=range_id, pair=pair, scope=scope, coupling=coupling, status='STOP',
                                  reason='nav_identity_mismatch', baseline_usd=text(base), lower_usd='UNKNOWN',
                                  upper_usd='UNKNOWN', possible_signs='UNKNOWN', can_equal='UNKNOWN',
                                  lower_witness='UNKNOWN', upper_witness='UNKNOWN', equal_witness='UNKNOWN')
                    proof = []
                else:
                    result, proof = bound(books, amounts, events, left, right, scope, coupling)
                ranges.append(result)
                witnesses.extend(proof)
    return dict(decomposition=decomposition, ranges=ranges, witnesses=witnesses)


def load_inputs(root):
    """Сверить четыре входа и полные ключи ранее открытых прав"""
    root = Path(root).resolve()
    tables = {}
    for path, digest in INPUT_PINS.items():
        try:
            raw = (root / path).read_bytes()
        except OSError as error:
            raise ValueError('input_unavailable:' + path) from error
        require(sha(raw) == digest, 'input_hash_mismatch:' + path)
        tables[path] = parse_csv(raw)
    books_raw = _indexed(tables[BOOKS], 'books')
    deps = _indexed(tables[DEPENDENCIES], 'dependencies')
    fe_rows = [r for r in tables[BETWEEN] if (r['security_id'], r['origin']) == FE]
    require(len(fe_rows) == 1, 'fe_calendar_key_mismatch')
    fe_calendar = fe_rows[0]
    require((fe_calendar['symbol'], fe_calendar['planned_date'], fe_calendar['weekday'],
             fe_calendar['previous_session'], fe_calendar['next_session'], fe_calendar['D20'],
             fe_calendar['issuer_period'], fe_calendar['issuer_day'], fe_calendar['account_credit'],
             fe_calendar['cash_available']) ==
            ('FE', '2020-03-01', '7', '2020-02-28', '2020-03-02', 'MATCH', '2020-Q1',
             'UNKNOWN', 'UNKNOWN', 'UNKNOWN'),
            'fe_calendar_context_mismatch')
    books = {}
    for model in MODELS:
        row, dep = books_raw[model], deps[model]
        require((row['slot'], row['authorization']) == ({'H': '7', 'B': '8', 'M': '9'}[model], 'NOT_GRANTED')
                and (dep['last_close'], dep['fe_origin'], dep['fe_plan'], dep['queue_status'],
                     dep['cash_evidence'], dep['account_advanced']) ==
                ('2020-02-28', FE[1], '2020-03-01', 'STOP', 'UNKNOWN', '0'), 'book_context_mismatch:' + model)
        books[model] = dict(nav=money(row['nav_usd']), equity=money(row['equity_usd']), cash=money(row['cash_usd']))
    rights, amounts, metadata = [], {}, {}
    require(len(tables[PRIOR]) == 18, 'open_right_count_mismatch')
    for row in tables[PRIOR]:
        model = row['model']
        key = row['security_id'], row['origin']
        identity = model, key
        require(model in MODELS and key[0] and key[1] and identity not in amounts, 'duplicate_open_right')
        require(row['status_at_2020_02_28'] == 'OPEN' and row['book_stop_reason'] == 'overdue_open_right'
                and row['book_reachability'] == 'STOP_2020_03_02' and row['actual_credit'] == 'UNKNOWN'
                and row['cash_available_date'] == row['cash_available_amount'] == 'UNKNOWN', 'right_context_mismatch')
        if key == FE:
            require(row['planned_session'] == 'NO' and row['independent_plan_status'] == 'NONSESSION_STOP',
                    'fe_non_session_mismatch')
        quantity = row['quantity_before']
        require(quantity.isdigit() and str(int(quantity)) == quantity, 'invalid_right_quantity')
        event = dict(key=key, symbol=row['symbol'], planned_date=row['planned_date'])
        require(key not in metadata or metadata[key] == event, 'right_event_mismatch')
        metadata[key] = event
        amount = money(row['amount_usd'])
        amounts[identity] = amount
        rights.append(dict(model=model, security_id=key[0], origin=key[1], symbol=row['symbol'],
                           planned_date=row['planned_date'], quantity_before=quantity, amount_usd=text(amount),
                           amount_status='UNKNOWN' if amount is None else 'KNOWN',
                           status_at_2020_02_28=row['status_at_2020_02_28'],
                           book_reachability=row['book_reachability'], book_stop_reason=row['book_stop_reason'],
                           actual_credit=row['actual_credit'],
                           cash_available_date=row['cash_available_date'], cash_available_amount=row['cash_available_amount']))
    require(len(metadata) == 6 and FE in metadata and all((model, key) in amounts
            for model in MODELS for key in metadata), 'open_right_event_coverage_mismatch')
    events = sorted(metadata.values(), key=lambda event: (event['key'][1], event['key'][0]))
    require(metadata[FE]['symbol'] == 'FE' and metadata[FE]['planned_date'] == '2020-03-01', 'fe_event_mismatch')
    for model in MODELS:
        fe = amounts[(model, FE)]
        dep_fe, calendar_fe = money(deps[model]['fe_usd']), money(fe_calendar[model])
        require(fe is None or dep_fe is None or fe == dep_fe, 'fe_dependency_mismatch:' + model)
        require(fe is None or calendar_fe is None or fe == calendar_fe, 'fe_calendar_amount_mismatch:' + model)
        values = [amounts[(model, event['key'])] for event in events]
        dep_total = money(deps[model]['open_rights_usd'])
        require(any(value is None for value in values) or dep_total is None
                or sum(values, Fraction(0)) == dep_total, 'right_total_mismatch:' + model)
    require(amounts[('B', FE)] in (None, Fraction(0)), 'zero_fe_b_mismatch')
    return books, amounts, events, rights


def compute(root):
    books, amounts, events, rights = load_inputs(root)
    result = analyze(books, amounts, events)
    require(all(row['identity_status'] != 'STOP' for row in result['decomposition']), 'nav_identity_mismatch')
    result['rights'] = rights
    result['input_versions'] = dict(sorted(INPUT_PINS.items()))
    return result
