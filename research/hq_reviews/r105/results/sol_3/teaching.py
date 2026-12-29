"""Изолированное сравнение сроков и переход с продажей T000 из TEST."""

from rights import accrue, release


OLD = {'T000': 40, 'T001': 30, 'T002': 20, 'T003': 10}
SALE_MICRO = 399_880_000
SALE_STEPS = (0, 299, 599)
MODES = ('NEXT', 'EVEN')


def split_claims(claims):
    return {kind: sum(amount for key, amount in claims.items() if key[4] == kind) for kind in ('D', 'S')}


def tape(fixture):
    cash = dict.fromkeys(MODES, 0)
    claims = {mode: {} for mode in MODES}
    settled = {mode: set() for mode in MODES}
    rows, comparisons = [], []
    for step in range(600):
        openings = {mode: release(step, cash[mode], claims[mode], mode) for mode in MODES}
        # Текущие начисления появляются после погашения прежнего остатка
        later = fixture.outcome(step)
        if later['step'] != step:
            raise ValueError(f'STOP TEACHING_STEP_MISMATCH {step}')
        sales = {'T000': SALE_MICRO} if step in SALE_STEPS else {}
        new = accrue(step, OLD, later['units'], sales)
        accrued = split_claims(new)
        rows_on_step = {}
        for mode, (opening, pending) in openings.items():
            prior = claims[mode]
            paid = {key: amount for key, amount in prior.items() if key not in pending}
            if settled[mode].intersection(paid) or pending.keys() & new.keys():
                raise ValueError(f'STOP DUPLICATE_TAPE_CLAIM {mode} {step}')
            if opening + sum(pending.values()) != cash[mode] + sum(prior.values()):
                raise ValueError(f'STOP RELEASE_NOMINAL_MISMATCH {mode} {step}')
            end_claims = {**pending, **new}
            row = tape_row(step, mode, cash[mode], opening, paid, pending, accrued, end_claims)
            rows.append(row)
            rows_on_step[mode] = row
            settled[mode].update(paid)
            cash[mode], claims[mode] = opening, end_claims
        a, b = (rows_on_step[mode] for mode in MODES)
        gap = a['opening_cash_micro'] - b['opening_cash_micro']
        if a['end_nominal_micro'] != b['end_nominal_micro'] or gap != b['carried_rights_micro'] - a['carried_rights_micro']:
            raise ValueError(f'STOP TAPE_NOMINAL_MISMATCH {step}')
        comparisons.append({
            'step': step, 'next_cash_micro': a['opening_cash_micro'], 'even_cash_micro': b['opening_cash_micro'],
            'next_minus_even_micro': gap, 'next_end_rights_micro': a['end_rights_micro'],
            'even_end_rights_micro': b['end_rights_micro'], 'next_end_sales_micro': a['end_sales_micro'],
            'even_end_sales_micro': b['end_sales_micro'], 'end_nominal_micro': a['end_nominal_micro'],
        })
    return rows, comparisons, claims


def tape_row(step, mode, cash, opening, paid, pending, accrued, end_claims):
    released = split_claims(paid)
    carried = split_claims(pending)
    terminal = split_claims(end_claims)
    return {
        'step': step, 'mode': mode, 'cash_before_micro': cash, 'opening_cash_micro': opening,
        'paid_rights_micro': released['D'], 'paid_sales_micro': released['S'],
        'paid_keys': '|'.join(sorted(paid)), 'carried_rights_micro': carried['D'], 'carried_sales_micro': carried['S'],
        'carried_keys': '|'.join(sorted(pending)), 'new_rights_micro': accrued['D'], 'new_sales_micro': accrued['S'],
        'end_rights_micro': terminal['D'], 'end_sales_micro': terminal['S'],
        'end_nominal_micro': opening + terminal['D'] + terminal['S'],
    }


def prescribed_fixture_sale(fixture, step, key, quantity):
    signal = fixture.signal(step)
    if key in signal['active']:
        raise ValueError(f'STOP FIXTURE_EXIT_MEMBERSHIP {step} {key}')
    mark = signal['marks'][key]
    limit = mark - mark // 1000
    later = fixture.outcome(step)
    price = later['prices'].get(key)
    if price is None:
        raise ValueError(f'UNKNOWN FIXTURE_EXIT_PRICE {step} {key}')
    if price < limit:
        raise ValueError(f'STOP FIXTURE_EXIT_NOT_EXECUTABLE {step} {key}')
    # Одна предписанная к проверке продажа, без расчета целей и соседних заявок
    return later, {'sale_step': step, 'sale_mark_cents': mark, 'sale_limit_cents': limit,
                   'sale_price_cents': price, 'sale_fee_micro': quantity * price * 3,
                   'sale_net_micro': quantity * price * 9997}


def actual_fixture_exit(fixture):
    """Один заданный полный выход в TEST на границе шагов 0 и 1."""
    key, quantity = 'T000', OLD['T000']
    if key not in fixture.signal(0)['active']:
        raise ValueError('STOP FIXTURE_EXIT_INITIAL_MEMBERSHIP')
    old = {key: quantity}
    accrued = accrue(0, old, fixture.outcome(0)['units'], {})
    later, sale = prescribed_fixture_sale(fixture, 1, key, quantity)
    new = accrue(1, old, later['units'], {key: sale['sale_net_micro']})
    states = []
    for mode in MODES:
        opening, pending = release(1, 0, accrued, mode)
        end = {**pending, **new}
        next_cash, next_pending = release(2, opening, end, mode)
        states.append({'mode': mode, 'before_sale_cash_micro': opening, 'claims_after_sale': end,
                       'position_after_sale': {}, 'next_opening_cash_micro': next_cash,
                       'next_pending': next_pending})
    return {'status': 'SYNTHETIC_ONLY', 'security': key, 'quantity': quantity, 'old_step': 0, 'release_step': 2,
            'active_on_step_0': True, 'active_on_step_1': False, **sale, 'old_rights': accrued,
            'claims_created_on_sale_step': new, 'states': states}


def right_on_sale_step(fixture):
    """Шаг 3 дает ненулевую ставку T000 при заданном старом остатке вне состава."""
    key, quantity = 'T000', OLD['T000']
    later, sale = prescribed_fixture_sale(fixture, 3, key, quantity)
    claims = accrue(3, {key: quantity}, later['units'], {key: sale['sale_net_micro']})
    cash, pending = release(4, 0, claims, 'EVEN')
    after, closed = release(5, cash, pending, 'EVEN')
    return {'status': 'SYNTHETIC_ONLY', 'security': key, 'quantity_before_sale': quantity,
            'position_after_sale': {}, **sale, 'claims_created_on_sale_step': claims,
            'opening_step_4_micro': cash, 'pending_on_step_4': pending,
            'opening_step_5_micro': after, 'pending_on_step_5': closed}
