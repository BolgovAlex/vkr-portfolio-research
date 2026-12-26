"""Линейные разности с фиксированными правами и общими ценами"""

from datetime import date

from .inputs import FORMS, KEYS, MODELS, PAIRS, SCOPE, Stop, integer, require


KEY_FIELDS = ('key', 'security_id', 'symbol', 'date', 'unit', 'anchor', 'value', 'low', 'high', 'scope')
FORM_HEAD = ('model', 'variant', 'constant_micro', 'known_micro', 'scope')
VARIANTS = ('OLD', 'EXIT', 'FULL')
ANALYSIS_OPEN = 'OPEN'
ANALYSIS_BAND = 'BAND20'


def read_keys(sources, metrics):
    prices = {}
    rights = {}
    full_values = {}
    excluded = []
    for row in sources.table(KEYS, KEY_FIELDS):
        key, sid, symbol = (row[prop] for prop in ('key', 'security_id', 'symbol'))
        ref = {'key': key}
        day_text = row['date']
        try:
            day = date.fromisoformat(day_text)
        except ValueError as error:
            raise Stop('invalid valuation or event date', ref) from error
        require(key not in full_values and sid and symbol and row['scope'] == SCOPE and day.isoformat() == day_text,
                'invalid or duplicate R52 key', ref)
        value, low, high = (integer(row[field], ref) for field in ('value', 'low', 'high'))
        if key.startswith('P:'):
            anchor = integer(row['anchor'], ref)
            require(key == f'P:{sid}' and key in metrics and metrics[key]['symbol'] == symbol
                    and metrics[key]['anchor_cents'] == anchor and row['unit'] == 'cents' and day_text == '2020-02-28'
                    and value >= 0 and anchor > 0 and low == (4 * anchor + 4) // 5 and high == 6 * anchor // 5,
                    'price key or BAND20 limits differ from the prepared input', ref)
            prices[key] = {'value': value, 'low': low, 'high': high, 'symbol': symbol}
            if not low <= value <= high:
                excluded.append(key)
        else:
            require(key == f'D:{sid}:{day_text}' and f'P:{sid}' in metrics and metrics[f'P:{sid}']['symbol'] == symbol
                    and row['unit'] == 'micro' and not row['anchor'] and '2020-02-03' < day_text <= '2020-02-28'
                    and low == 0 < high == value, 'invalid event model or date', ref)
            rights[key] = value
        full_values[key] = value
    require(set(prices) == set(metrics) and len(rights) == 7, 'price or rights coverage differs from R52')
    return prices, rights, full_values, sorted(excluded)


def read_forms(sources, full_values):
    form_keys = tuple(sorted(full_values))
    rows = sources.table(FORMS, (*FORM_HEAD, *form_keys))
    forms = {}
    for row in rows:
        model, variant = row['model'], row['variant']
        identity = (model, variant)
        key = {'model': model, 'variant': variant}
        require(model in MODELS and variant in VARIANTS and identity not in forms and row['scope'] == SCOPE,
                'invalid or duplicate accounting form', key)
        constant = integer(row['constant_micro'], key)
        known = integer(row['known_micro'], key)
        coefficients = {name: integer(row[name], key) for name in form_keys}
        require(known == constant + sum(weight * full_values[name] for name, weight in coefficients.items()) and known > 0,
                'form does not reconcile to the saved total', key)
        forms[identity] = {'constant_micro': constant, 'coefficients': coefficients, 'known_micro': known}
    require(set(forms) == {(m, v) for m in MODELS for v in VARIANTS}, 'incomplete accounting forms')
    return forms


def difference(left, right, price_keys, rights, *, family, model='', pair=''):
    weights = {key: left['coefficients'][key] - right['coefficients'][key] for key in (*price_keys, *rights)}
    constant = left['constant_micro'] - right['constant_micro'] + sum(weights[key] * value for key, value in rights.items())
    baseline = left['known_micro'] - right['known_micro']
    return {'known_micro': baseline, 'sign': (baseline > 0) - (baseline < 0), 'constant_micro': constant,
            'coefficients': {key: weights[key] for key in price_keys}, 'family': family, 'model': model, 'pair': pair}


def active_pair(left, right):
    baseline = left['known_micro'] - right['known_micro']
    return {'known_micro': baseline, 'sign': (baseline > 0) - (baseline < 0),
            'constant_micro': left['constant_micro'] - right['constant_micro'],
            'coefficients': {key: value - right['coefficients'][key] for key, value in left['coefficients'].items()},
            'family': 'ACTIVE', 'model': '', 'pair': f"{left['model']}-{right['model']}"}


def prepare_claims(sources, metrics):
    prices, rights, full_values, excluded = read_keys(sources, metrics)
    forms = read_forms(sources, full_values)
    price_keys = tuple(sorted(prices))
    active = {m: difference(forms[m, 'FULL'], forms[m, 'EXIT'], price_keys, rights, family='ACTIVE', model=m) for m in MODELS}
    claims = {f'A_{m}': active[m] for m in MODELS}
    claims.update({f'A_{l}-{r}': active_pair(active[l], active[r]) for l, r in PAIRS})
    for name, left, right in (('BM', 'B', 'M'), ('MH', 'M', 'H')):
        claims[name] = difference(forms[left, 'FULL'], forms[right, 'FULL'], price_keys, rights,
                                  family='MAIN', pair=f'{left}-{right}')
    claims.update({f'G_{m}': difference(forms[m, 'FULL'], forms[m, 'OLD'], price_keys, rights, family='MAIN', model=m)
                   for m in MODELS})
    for name, form in claims.items():
        total = form['constant_micro'] + sum(q * prices[key]['value'] for key, q in form['coefficients'].items())
        require(total == form['known_micro'], 'price-only form does not reconcile with fixed rights', {'claim': name})
    modes = {ANALYSIS_OPEN: 'OK', ANALYSIS_BAND: 'INCOMPATIBLE' if excluded else 'OK'}
    return prices, claims, modes, rights, excluded
