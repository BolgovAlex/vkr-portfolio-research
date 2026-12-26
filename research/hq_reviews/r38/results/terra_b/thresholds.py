"""Точные границы разности NAV при ограниченной разнице долей прав"""

import csv
from fractions import Fraction
import hashlib
import io
from pathlib import Path

RIGHTS = 'research/hq_reviews/r37/results/terra_b/output/rights.csv'
BOOKS = 'research/hq_reviews/r35/inputs/books.csv'
ENDPOINTS = 'research/hq_reviews/r38/inputs/rights.csv'
INPUT_PINS = {
    RIGHTS: '7e02996d70ccad6914f54831cd6d8f1dd78ec04d86b7910d0ecb09c86622bebf',
    BOOKS: '4828c79979cae9e84f54c5a4ea67dedd23f0592627fd6ecd9cb565d50ebf95a9',
    ENDPOINTS: '2f636ed882830f42d6e71b1481e1b50d440e40815353f5ef642aa3b7e20c3e0c',
}
MODELS = ('H', 'B', 'M')
PAIRS = (('H', 'B'), ('H', 'M'), ('B', 'M'))
EVENTS = (
    ('CUSIP.337932107', '2020-02-06', 'FE'),
    ('CUSIP.025537101', '2020-02-07', 'AEP'),
    ('CUSIP.209115104', '2020-02-18', 'ED'),
    ('CUSIP.478160104', '2020-02-24', 'JNJ'),
    ('CUSIP.25746U109', '2020-02-27', 'D'),
    ('CUSIP.539830109', '2020-02-28', 'LMT'),
)
FE = EVENTS[0][:2]
WITNESS_FIELDS = (
    'curve_id', 'pair', 'scope', 'target', 'delta', 'security_id', 'origin', 'symbol',
    'coefficient_model', 'coefficient', 'amount_usd', 'contribution_usd', 'achieved_difference_usd',
    'source_flow_status', 'actual_credit',
)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def money(value):
    if value is None or value in ('', 'UNKNOWN'):
        return None
    require(type(value) is str and value.strip() == value, 'invalid_amount')
    try:
        result = Fraction(value)
    except (ValueError, ZeroDivisionError) as error:
        raise ValueError('invalid_amount') from error
    require(result >= 0, 'negative_amount')
    return result


def text(value):
    """Точная десятичная запись при конечном разложении, иначе дробь"""
    if value is None:
        return 'UNKNOWN'
    value = Fraction(value)
    n = value.denominator
    twos = fives = 0
    while n % 2 == 0:
        n //= 2
        twos += 1
    while n % 5 == 0:
        n //= 5
        fives += 1
    if n != 1:
        return str(value)
    places = max(twos, fives)
    scaled = abs(value.numerator) * (10 ** places // value.denominator)
    sign = '-' if value < 0 else ''
    if not places:
        return sign + str(scaled)
    whole, fractional = divmod(scaled, 10 ** places)
    return (sign + str(whole) + '.' + str(fractional).zfill(places)).rstrip('0').rstrip('.')


def parse_csv(raw):
    reader = csv.DictReader(io.StringIO(raw.decode('utf-8'), newline=''), strict=True)
    require(reader.fieldnames and len(set(reader.fieldnames)) == len(reader.fieldnames), 'invalid_csv_header')
    rows = list(reader)
    require(all(None not in row and None not in row.values() for row in rows), 'invalid_csv_row')
    return rows


def load_inputs(root):
    """Прочитать только три заранее закрепленных файла"""
    root = Path(root).resolve()
    tables = {}
    for path, digest in INPUT_PINS.items():
        try:
            raw = (root / path).read_bytes()
        except OSError as error:
            raise ValueError('input_unavailable:' + path) from error
        require(sha(raw) == digest, 'input_hash_mismatch:' + path)
        tables[path] = parse_csv(raw)
    book_rows = {}
    for row in tables[BOOKS]:
        model = row['model']
        require(model in MODELS and model not in book_rows, 'duplicate_or_invalid_book')
        require((row['slot'], row['authorization']) == ({'H': '7', 'B': '8', 'M': '9'}[model], 'NOT_GRANTED'),
                'book_context_mismatch')
        book_rows[model] = row
    require(set(book_rows) == set(MODELS), 'incomplete_books')
    books = {model: {key: money(book_rows[model][key + '_usd']) for key in ('nav', 'cash', 'equity')}
             for model in MODELS}
    symbols = {(sid, origin): symbol for sid, origin, symbol in EVENTS}
    amounts = {}
    for row in tables[RIGHTS]:
        model, key = row['model'], (row['security_id'], row['origin'])
        identity = model, key
        require(model in MODELS and key in symbols and row['symbol'] == symbols[key] and identity not in amounts,
                'duplicate_or_invalid_right')
        require((row['status_at_2020_02_28'], row['book_reachability'], row['book_stop_reason'],
                 row['actual_credit'], row['cash_available_date'], row['cash_available_amount']) ==
                ('OPEN', 'STOP_2020_03_02', 'overdue_open_right', 'UNKNOWN', 'UNKNOWN', 'UNKNOWN'),
                'right_context_mismatch')
        qty = row['quantity_before']
        require(qty.isdigit() and str(int(qty)) == qty, 'invalid_right_quantity')
        value = money(row['amount_usd'])
        require(row['amount_status'] == ('UNKNOWN' if value is None else 'KNOWN'), 'right_amount_status_mismatch')
        amounts[identity] = value
    require(len(tables[RIGHTS]) == 18 and len(amounts) == 18
            and all((model, event[:2]) in amounts for model in MODELS for event in EVENTS), 'incomplete_rights')
    require(amounts['B', FE] in (None, Fraction(0)), 'zero_fe_b_mismatch')
    for model in MODELS:
        values = [amounts[model, event[:2]] for event in EVENTS]
        if all(value is not None for value in values) and all(books[model][k] is not None for k in ('nav', 'cash', 'equity')):
            require(books[model]['nav'] == books[model]['cash'] + books[model]['equity'] + sum(values, Fraction(0)),
                    'nav_identity_mismatch:' + model)
    endpoints = {}
    for row in tables[ENDPOINTS]:
        key = row['pair'], row['scope'], row['coupling']
        require(key not in endpoints and row['credit'] == 'UNKNOWN', 'duplicate_or_invalid_endpoint')
        endpoints[key] = row
    require(len(endpoints) == 12 and set(endpoints) == {
        (left + '-' + right, scope, coupling) for left, right in PAIRS for scope in ('FE_ONLY', 'ALL_EVENTS')
        for coupling in ('COMMON_BY_EVENT', 'INDEPENDENT_BY_BOOK')}, 'endpoint_coverage_mismatch')
    return books, amounts, endpoints


def _extreme_vector(amounts, left, right, selected, delta, target):
    require(isinstance(delta, Fraction) and 0 <= delta <= 1, 'invalid_delta')
    result = {}
    for sid, origin, symbol in EVENTS:
        key = sid, origin
        if key not in selected:
            result[key] = Fraction(0), Fraction(0)
            continue
        x, y = amounts[left, key], amounts[right, key]
        require(x is not None and y is not None, 'missing_selected_amount')
        if target == 'LOWER':
            result[key] = (Fraction(1), 1 - delta) if x >= y else (delta, Fraction(0))
        elif target == 'UPPER':
            result[key] = (1 - delta, Fraction(1)) if y >= x else (Fraction(0), delta)
        else:
            raise ValueError('invalid_target')
    return result


def _evaluate(base, amounts, left, right, selected, vector, delta):
    require(set(vector) == {event[:2] for event in EVENTS} and 0 <= delta <= 1, 'invalid_witness')
    value = base
    for key, (a, b) in vector.items():
        require(0 <= a <= 1 and 0 <= b <= 1 and abs(a - b) <= delta, 'witness_delta_violation')
        if key not in selected:
            require(a == b == 0, 'nonzero_outside_scope')
        else:
            value += -a * amounts[left, key] + b * amounts[right, key]
    return value


def _witness_rows(curve_id, left, right, scope, target, delta, vector, base, amounts, selected):
    value = _evaluate(base, amounts, left, right, selected, vector, delta)
    rows = []
    third = next(model for model in MODELS if model not in (left, right))
    for sid, origin, symbol in EVENTS:
        key = sid, origin
        a, b = vector[key]
        coefficients = {left: a, right: b, third: a}
        require(all(abs(coefficients[x] - coefficients[y]) <= delta for x, y in PAIRS),
                'third_book_delta_violation')
        for model in MODELS:
            amount = amounts.get((model, key))
            if key not in selected:
                contribution = 'NOT_IN_SCOPE'
            elif model == left:
                contribution = text(-coefficients[model] * amount)
            elif model == right:
                contribution = text(coefficients[model] * amount)
            else:
                contribution = 'NOT_IN_PAIR'
            rows.append(dict(curve_id=curve_id, pair=left + '-' + right, scope=scope, target=target,
                             delta=str(delta), security_id=sid, origin=origin, symbol=symbol,
                             coefficient_model=model, coefficient=str(coefficients[model]), amount_usd=text(amount),
                             contribution_usd=contribution, achieved_difference_usd=text(value),
                             source_flow_status='STOP_2020_03_02', actual_credit='UNKNOWN'))
    return rows, value


def curve(books, amounts, left, right, scope):
    """Построить одну пару аффинных границ и точные свидетели"""
    require((left, right) in PAIRS and scope in ('FE_ONLY', 'ALL_EVENTS'), 'invalid_curve_request')
    pair, selected = left + '-' + right, {event[:2] for event in EVENTS if scope == 'ALL_EVENTS' or event[:2] == FE}
    curve_id = pair + '|' + scope
    left_nav, right_nav = books[left]['nav'], books[right]['nav']
    base = None if left_nav is None or right_nav is None else left_nav - right_nav
    missing = any(amounts.get((model, key)) is None for model in (left, right) for key in selected)
    common = dict(curve_id=curve_id, pair=pair, scope=scope)
    if base is None or missing:
        result = dict(**common, status='UNKNOWN', reason='missing_nav_or_selected_amount', baseline_usd=text(base),
                      lower_intercept_usd='UNKNOWN', lower_delta_coefficient_usd='UNKNOWN',
                      upper_intercept_usd='UNKNOWN', upper_delta_coefficient_usd='UNKNOWN',
                      tie_status='UNKNOWN', tie_delta_min='UNKNOWN', tie_minimum_attained='UNKNOWN',
                      strict_reverse_status='UNKNOWN', strict_infimum_delta='UNKNOWN',
                      strict_infimum_attained='UNKNOWN', strict_minimum_delta='UNKNOWN',
                      strict_condition='UNKNOWN', strict_sample_delta='UNKNOWN',
                      source_flow_status='STOP_2020_03_02', actual_credit='UNKNOWN', cash_available='UNKNOWN')
        return result, []
    require(all(isinstance(amounts[model, key], (int, Fraction)) and amounts[model, key] >= 0
                for model in (left, right) for key in selected), 'invalid_selected_amount')
    lower0 = base - sum((max(amounts[left, k] - amounts[right, k], Fraction(0)) for k in selected), Fraction(0))
    upper0 = base + sum((max(amounts[right, k] - amounts[left, k], Fraction(0)) for k in selected), Fraction(0))
    slope = sum((min(amounts[left, k], amounts[right, k]) for k in selected), Fraction(0))
    require(lower0 <= base <= upper0 and slope >= 0, 'invalid_curve')
    tie = None
    if lower0 <= 0 <= upper0:
        tie = Fraction(0)
    elif slope:
        candidate = -upper0 / slope if upper0 < 0 else lower0 / slope
        if 0 <= candidate <= 1:
            tie = candidate
    strict, infimum, attained, minimum, condition, sample = 'NOT_REACHABLE', None, 'NOT_APPLICABLE', None, 'NONE', None
    if base == 0:
        strict, condition = 'NOT_APPLICABLE_BASELINE_ZERO', 'BASELINE_ZERO'
    else:
        endpoint0 = upper0 if base < 0 else lower0
        endpoint1 = upper0 + slope if base < 0 else lower0 - slope
        already = endpoint0 > 0 if base < 0 else endpoint0 < 0
        possible = endpoint1 > 0 if base < 0 else endpoint1 < 0
        if already:
            strict, infimum, attained, minimum, condition, sample = 'REACHABLE', Fraction(0), 'YES', Fraction(0), '0<=delta<=1', Fraction(0)
        elif possible:
            require(tie is not None and tie < 1, 'strict_threshold_mismatch')
            strict, infimum, attained, minimum = 'REACHABLE', tie, 'NO', None
            condition, sample = 'delta>' + str(tie) + ';delta<=1', (tie + 1) / 2
    result = dict(**common, status='PASS', reason='conditional_arithmetic_only', baseline_usd=text(base),
                  lower_intercept_usd=text(lower0), lower_delta_coefficient_usd=text(-slope),
                  upper_intercept_usd=text(upper0), upper_delta_coefficient_usd=text(slope),
                  tie_status='REACHABLE' if tie is not None else 'NOT_REACHABLE',
                  tie_delta_min=str(tie) if tie is not None else 'NOT_REACHABLE',
                  tie_minimum_attained='YES' if tie is not None else 'NOT_APPLICABLE',
                  strict_reverse_status=strict, strict_infimum_delta=str(infimum) if infimum is not None else 'NOT_APPLICABLE',
                  strict_infimum_attained=attained, strict_minimum_delta=str(minimum) if minimum is not None else
                  ('NOT_ATTAINED' if strict == 'REACHABLE' else 'NOT_APPLICABLE'),
                  strict_condition=condition, strict_sample_delta=str(sample) if sample is not None else 'NOT_APPLICABLE',
                  source_flow_status='STOP_2020_03_02', actual_credit='UNKNOWN', cash_available='UNKNOWN')
    witnesses = []
    for delta in (Fraction(0), Fraction(1)):
        for target in ('LOWER', 'UPPER'):
            vector = _extreme_vector(amounts, left, right, selected, delta, target)
            rows, value = _witness_rows(curve_id, left, right, scope, target + '_D' + str(delta), delta,
                                        vector, base, amounts, selected)
            expected = lower0 - slope * delta if target == 'LOWER' else upper0 + slope * delta
            require(value == expected, 'endpoint_witness_mismatch')
            witnesses.extend(rows)
    if tie is not None:
        lower = lower0 - slope * tie
        upper = upper0 + slope * tie
        low_vector = _extreme_vector(amounts, left, right, selected, tie, 'LOWER')
        high_vector = _extreme_vector(amounts, left, right, selected, tie, 'UPPER')
        weight = Fraction(0) if lower == upper else -lower / (upper - lower)
        require(0 <= weight <= 1, 'tie_interpolation_outside_range')
        vector = {key: tuple((1 - weight) * x + weight * y for x, y in zip(low_vector[key], high_vector[key]))
                  for key in low_vector}
        rows, value = _witness_rows(curve_id, left, right, scope, 'TIE_MIN', tie, vector, base, amounts, selected)
        require(value == 0, 'tie_witness_mismatch')
        witnesses.extend(rows)
    if sample is not None:
        target = 'UPPER' if base < 0 else 'LOWER'
        vector = _extreme_vector(amounts, left, right, selected, sample, target)
        rows, value = _witness_rows(curve_id, left, right, scope, 'STRICT_SAMPLE', sample, vector,
                                    base, amounts, selected)
        require(value > 0 if base < 0 else value < 0, 'strict_witness_mismatch')
        witnesses.extend(rows)
    return result, witnesses


def analyze(books, amounts):
    """Вычислить все пары, не заменяя пропуски нулем"""
    curves, witnesses = [], []
    for left, right in PAIRS:
        for scope in ('FE_ONLY', 'ALL_EVENTS'):
            result, proof = curve(books, amounts, left, right, scope)
            curves.append(result)
            witnesses.extend(proof)
    return dict(curves=curves, witnesses=witnesses)


def compare_endpoints(curves, endpoints):
    """Сверить общие доли при нуле и независимые доли при единице с R37"""
    output = []
    by_id = {(row['pair'], row['scope']): row for row in curves}
    require(len(by_id) == 6, 'curve_coverage_mismatch')
    for left, right in PAIRS:
        for scope in ('FE_ONLY', 'ALL_EVENTS'):
            row = by_id[left + '-' + right, scope]
            for coupling, delta in (('COMMON_BY_EVENT', Fraction(0)), ('INDEPENDENT_BY_BOOK', Fraction(1))):
                reference = endpoints[left + '-' + right, scope, coupling]
                expected_lower, expected_upper = reference['minimum_usd'], reference['maximum_usd']
                if row['status'] == 'UNKNOWN':
                    lower = upper = 'UNKNOWN'
                    status, reason = 'UNKNOWN', 'missing_nav_or_selected_amount'
                else:
                    lower = text(Fraction(row['lower_intercept_usd']) + delta * Fraction(row['lower_delta_coefficient_usd']))
                    upper = text(Fraction(row['upper_intercept_usd']) + delta * Fraction(row['upper_delta_coefficient_usd']))
                    baseline = Fraction(row['baseline_usd'])
                    can_tie = Fraction(lower) <= 0 <= Fraction(upper)
                    reverse = (baseline < 0 and Fraction(upper) > 0) or (baseline > 0 and Fraction(lower) < 0)
                    require(Fraction(reference['baseline_usd']) == baseline
                            and Fraction(expected_lower) == Fraction(lower) and Fraction(expected_upper) == Fraction(upper)
                            and reference['can_tie'] == ('YES' if can_tie else 'NO')
                            and reference['can_reverse'] == ('True' if reverse else 'False'), 'endpoint_mismatch')
                    status, reason = 'PASS', 'exact_match_to_r37'
                output.append(dict(pair=left + '-' + right, scope=scope, coupling=coupling, delta=str(delta),
                                   expected_lower_usd=expected_lower, observed_lower_usd=lower,
                                   expected_upper_usd=expected_upper, observed_upper_usd=upper,
                                   status=status, reason=reason, actual_credit='UNKNOWN'))
    return output


def compute(root):
    books, amounts, endpoints = load_inputs(root)
    result = analyze(books, amounts)
    result['endpoint_checks'] = compare_endpoints(result['curves'], endpoints)
    result['input_versions'] = dict(sorted(INPUT_PINS.items()))
    return result
