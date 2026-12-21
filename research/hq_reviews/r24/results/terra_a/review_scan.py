"""Independent verification of R24 Terra A with no import of the candidate."""
import csv
import hashlib
import itertools
import json
import sys
from collections import Counter, defaultdict
from fractions import Fraction as F
from pathlib import Path

DATES = {'2019-12-31': '2020-01-02', '2020-01-31': '2020-02-03'}
BOOKS = ('H', 'B', 'M')
TRADE = ('model', 'signal', 'security_id')
ACCOUNT = ('model', 'signal')
RATE = F(3, 10000)
RADII = ('0', '1', '10', '100', 'LIMIT')
MODES = ('FULL_CAP', 'FREE_CAP')
COLUMNS = 'execution,security_id,side,model,radius,mode,qty,capacity,filled,walk_usd,gross_usd,fee_usd'.split(',')

def rows(path):
    with path.open(newline='', encoding='utf-8') as file:
        yield from csv.DictReader(file, strict=True)

def index(records, columns):
    out = {}
    for rec in records:
        key = tuple(rec[c] for c in columns)
        assert key not in out, key
        out[key] = rec
    return out

def equal_fields(actual, expected):
    for name, value in expected.items():
        seen = F(actual[name]) if isinstance(value, F) else str(actual[name])
        target = value if isinstance(value, F) else str(value)
        assert seen == target, (name, seen, target)

def qstr(x):
    return str(x.numerator) if x.denominator == 1 else f'{x.numerator}/{x.denominator}'

def check(root, out):
    inputs = root / 'r24/inputs'
    receipt = json.loads((out / 'input_hashes.json').read_text())
    for folder, manifest, prefix in ((root, 'sources.csv', ''), (inputs, 'kit.csv', 'r24/inputs/')):
        for rec in rows(inputs / manifest):
            name = rec['file']
            sha = hashlib.sha256((folder / name).read_bytes()).hexdigest()
            assert sha == rec['sha256'] == receipt[prefix + name], name
    for name in ('sources.csv', 'kit.csv'):
        assert hashlib.sha256((inputs / name).read_bytes()).hexdigest() == receipt['r24/inputs/' + name]
    assert len(receipt) == 14 and not json.loads((out / 'stops.json').read_text())

    trade_dir = root / 'r22/results/terra_a/first_answer/full'
    account_dir = root / 'r22/results/sol_2/output/full'
    orders = index(rows(root / 'r20/prefix/archive_orders.csv'), TRADE)
    fills = index(rows(trade_dir / 'fills.csv'), TRADE)
    fees = index(rows(trade_dir / 'expected_cost.csv'), TRADE)
    prepared_orders = index(rows(inputs / 'orders.csv'), TRADE)
    emitted_orders = index(rows(out / 'orders_audit.csv'), TRADE)
    positions = index(rows(account_dir / 'holdings.csv'), TRADE)
    prepared_positions = index(rows(inputs / 'positions.csv'), TRADE)
    emitted_positions = index(rows(out / 'positions_audit.csv'), TRADE)
    assert orders.keys() == fills.keys() == fees.keys() == prepared_orders.keys() == emitted_orders.keys() <= positions.keys()
    assert len(orders) == 67 and positions.keys() == prepared_positions.keys() == emitted_positions.keys()
    assert len(positions) == 106
    assert Counter(o['execution'] for o in orders.values()) == {'2020-01-02': 30, '2020-02-03': 37}
    prices = {}
    for signal, day in DATES.items():
        sample = rows(root / 'r21/market' / signal / 'closes.csv')
        prices.update(index((r for r in sample if r['date'] == day), ('date', 'security_id')))
    orders_by_pool = defaultdict(dict)
    account_orders = defaultdict(list)
    account_positions = defaultdict(list)
    for k, row in positions.items():
        model, signal, sid = k
        day = DATES[signal]
        price_row = prices[day, sid]
        price, held, mark = F(price_row['close_usd']), int(row['held_shares']), F(row['mark_usd'])
        assert price_row['status'] == 'conditional_nominal_vendor_close' and price > 0 and held >= 0
        q = int(orders[k]['signed_order']) if k in orders else 0
        account_positions[model, signal].append((held, mark, held + q, price))
        assert held + q >= 0
        base = dict(execution=day, held=held, signal_mark_usd=mark, close_usd=price)
        equal_fields(prepared_positions[k], base)
        equal_fields(emitted_positions[k], base | dict(signed_order=q, closing_shares=held + q,
                     status='OK', initial_status='OK', closing_status='OK', reason=''))
        if k not in orders:
            continue
        order, fill, fee = orders[k], fills[k], fees[k]
        side = 'BUY' if q > 0 else 'SELL'
        sign = 1 if q > 0 else -1
        limit, gross = F(order['order_limit_usd']), abs(q) * price
        assert q and limit > 0 and sign * (limit-price) >= 0
        equal_fields(order, dict(execution=day, held_at_signal=held, signal_mark_usd=mark))
        equal_fields(fill, dict(execution=day, archived_fill=q, fill_price_usd=price))
        equal_fields(fee, dict(execution=day, commission_usd=gross*RATE))
        equal_fields(prepared_orders[k], dict(execution=day, held=held, close_usd=price,
                     side=side, qty=abs(q), limit_usd=limit, archive_fee_usd=gross*RATE))
        equal_fields(emitted_orders[k], base | dict(side=side, qty=abs(q), limit_usd=limit,
                     gross_usd=gross, fee_usd=gross*RATE, status='OK', reason=''))
        orders_by_pool[day, sid, side][model] = (abs(q), price, limit)
        account_orders[model, signal].append((q, price, limit))

    state = index(rows(account_dir / 'state.csv'), ACCOUNT)
    journal = index(rows(root / 'r23/cash.csv'), ACCOUNT)
    daily = index((r for r in rows(account_dir / 'expected_daily.csv') if r['date'] in DATES.values()), ('book','date'))
    prepared_accounts = index(rows(inputs / 'accounts.csv'), ACCOUNT)
    emitted_accounts = index(rows(out / 'accounts_audit.csv'), ACCOUNT)
    assert state.keys() == journal.keys() == prepared_accounts.keys() == emitted_accounts.keys()
    assert set(state) == set(itertools.product(BOOKS, DATES))
    for k, s in state.items():
        model, signal = k
        day = DATES[signal]
        cash_journal, archive = journal[k], daily[model, day]
        p, o = account_positions[k], account_orders[k]
        start, start_rights = F(s['settled_usd']), F(s['rights_usd'])
        assert F(s['unsettled_usd']) == 0
        payment = F(cash_journal['payment_usd'])
        rights = F(archive['archive_rights_usd'])
        buy_gross = sum((q*c for q,c,_ in o if q > 0), F(0))
        sale_gross = sum((-q*c for q,c,_ in o if q < 0), F(0))
        reserve = sum((q*l for q,_,l in o if q > 0), F(0))*(1+RATE)
        spent, pending = buy_gross*(1+RATE), sale_gross*(1-RATE)
        cash = start-spent+payment
        equity = sum((last*c for _,_,last,c in p), F(0))
        nav0 = start+start_rights+sum((held*mark for held,mark,_,_ in p), F(0))
        nav = cash+pending+equity+rights
        commission = (buy_gross+sale_gross)*RATE
        assert 0 <= spent <= reserve <= start
        # The reference-price position changes cancel gross buys and sales in NAV.
        assert nav == start+payment+rights+sum((held*c for held,_,_,c in p), F(0))-commission
        equal_fields(s, dict(nav_usd=nav0))
        equal_fields(cash_journal, dict(execution=day, orders=len(o), cash_usd=start, reserve_usd=reserve,
                     after_reserve_usd=start-reserve, spent_usd=spent, after_buys_usd=start-spent,
                     sales_pending_usd=pending, close_cash_usd=cash))
        equal_fields(archive, dict(archive_settled_usd=cash, archive_unsettled_usd=pending,
                     archive_equity_usd=equity, archive_nav_usd=nav))
        base = dict(execution=day, orders=len(o), signal_nav_usd=nav0, signal_cash_usd=start,
                    reserved_usd=reserve, payment_after_trades_usd=payment, closing_rights_usd=rights)
        equal_fields(prepared_accounts[k], base | dict(archive_cash_usd=cash, archive_pending_usd=pending,
                     archive_equity_usd=equity, archive_fee_usd=commission, archive_nav_usd=nav))
        equal_fields(emitted_accounts[k], base | dict(cash_usd=cash, pending_usd=pending, equity_usd=equity,
                     fee_usd=commission, nav_usd=nav, signal_rights_usd=start_rights, status='OK',
                     after_reserve_usd=start-reserve, spent_usd=spent, after_buys_usd=start-spent, reason=''))

    emitted_pools = index(rows(out / 'pools.csv'), ('execution','security_id','side'))
    assert len(orders_by_pool) == 32 and orders_by_pool.keys() == emitted_pools.keys()
    expected_controls, stats = {}, defaultdict(Counter)
    for key, book in orders_by_pool.items():
        day, _, side = key
        d = 1 if side == 'BUY' else -1
        candidates = {(p,l) for _,p,l in book.values()}
        assert len(candidates) == 1
        c, limit = next(iter(candidates))
        t = 10000*d*(limit-c)/c
        quantities = {m: book[m][0] if m in book else 0 for m in BOOKS}
        qset = sorted({v for v in quantities.values() if v})
        n = qset[-1]
        equal_fields(emitted_pools[key], {f'q_{m}':v for m,v in quantities.items()} |
                     dict(N=n, positive_sizes=';'.join(map(str,qset)), C=c, L=limit, limit_radius_bp=t,
                          model_count=len(book), status='OK', reason=''))
        changes = {}
        widths = {r: min(d*(limit-c), F(r)*c/10000) if r != 'LIMIT' else d*(limit-c) for r in RADII}
        for mode, capacity in zip(MODES, (n, n//2)):
            walk = {}
            for r in RADII:
                ladder = [c]*(capacity//2) + [c+d*widths[r]]*(capacity-capacity//2)
                for m, (q, _, _) in book.items():
                    prefix = ladder[:q]
                    size, gross = len(prefix), sum(prefix, F(0))
                    cost = sum((d*(p-c) for p in prefix), F(0))
                    assert all(d*(limit-p) >= 0 for p in prefix)
                    expected_controls[key+(m,r,mode)] = (q,capacity,size,cost,gross,gross*RATE)
                    walk[m,r] = cost
            changes[mode] = sum(walk[m,'10'] != walk[m,'100'] for m in book)
        facts = dict(pool_rows=1, known_pools=1, unknown_pools=0, pools_multiple_positive_sizes=len(qset)>1,
                     pools_width_changes=widths['100']>widths['10'], pools_limit_reached_10_to_100=10<t<=100,
                     pools_limit_at_10=t==10, pools_limit_at_100=t==100, orders_known=len(book),
                     orders_width_changes=len(book)*(widths['100']>widths['10']),
                     orders_limit_reached_10_to_100=len(book)*(10<t<=100),
                     orders_limit_at_10=len(book)*(t==10), orders_limit_at_100=len(book)*(t==100),
                     orders_walk_changes_full=changes['FULL_CAP'], orders_walk_changes_free=changes['FREE_CAP'])
        for group in (day, 'ALL'):
            for k, v in facts.items():
                stats[group][k] += v
    with (out / 'controls.csv').open(newline='', encoding='utf-8') as f:
        reader = csv.reader(f, strict=True)
        assert next(reader) == COLUMNS
        sequence = list(reader)
    assert len(sequence) == len(expected_controls) == 670
    for actual, key in zip(sequence, sorted(expected_controls)):
        assert tuple(actual[:6]) == key
        assert actual[6:] == [qstr(x) for x in expected_controls[key]], key
    assert b'\r' not in (out / 'controls.csv').read_bytes()
    actual_summary = index(rows(out / 'summary.csv'), ('execution',))
    assert set(actual_summary) == {(day,) for day in stats}
    for day, expected in stats.items():
        equal_fields(actual_summary[day,], dict(expected))
    print('PASS 14 SHA, 67 orders, 106 positions, 6 NAV, 32 pools, 670 exact controls')
    for day, summary in stats.items():
        print(day, 'PASS', len(summary), 'summary fields', 'width/limit/walk FULL/FREE',
              *(summary[k] for k in ('pools_width_changes','pools_limit_reached_10_to_100',
                                    'orders_walk_changes_full','orders_walk_changes_free')))

if __name__ == '__main__':
    if len(sys.argv) != 2:
        raise SystemExit('usage: review_scan.py OUTPUT')
    check(Path(__file__).resolve().parents[3], Path(sys.argv[1]))
