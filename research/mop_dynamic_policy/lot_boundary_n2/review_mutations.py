from collections import Counter
import ast, csv, io, json, math, sys, runpy
from decimal import Decimal as D, Context, localcontext, ROUND_CEILING, ROUND_FLOOR
from fractions import Fraction as F
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

root, output = (Path(arg).resolve() for arg in sys.argv[1:3])
source = root / 'research/mop_dynamic_policy/lot_boundary_n2'
receipt = json.loads((output / 'receipt.json').read_bytes())
for name, expected in receipt['results_sha256'].items():
    assert sha256((output / name).read_bytes()).hexdigest() == expected
assert receipt['manifest_sha256'] == sha256((source / 'inputs.json').read_bytes()).hexdigest()
assert receipt['decisions'] == 36 and receipt['direction_rows'] == 1332
assert receipt['solver_calls'] == receipt['execution_calls'] == 0
decisions = {(r['model'], r['signal']): r for r in csv.DictReader((output / 'decisions.csv').open())}
intervals = list(csv.DictReader((output / 'intervals.csv').open()))
totals = Counter()

with localcontext(Context(prec=40)):
    for row in intervals:
        v = D(decisions[row['model'],row['signal']]['nav_usd'])
        p = D(row['mark_price_usd'])
        k = int(row['threshold_lots'])
        assert F(row['raw_target_shares_exact']) == F(row['saved_weight'])*F(v)/F(p)
        if not k:
            assert row['direction'] == 'down' and row['threshold_weight_exact'] == ''
            continue
        theta = F(p)*k/F(v)
        assert F(row['threshold_weight_exact']) == theta
        displacement = F(p)/(2*F(v))
        assert [int(w*F(v)/F(p)) for w in (theta-displacement,theta,theta+displacement)] == [k-1,k,k]
        dlo,dhi=D(row['decimal_cut_lower']),D(row['decimal_cut_upper'])
        assert dlo.next_plus() == dhi
        assert (int(v*dlo/p),int(v*dhi/p)) == (k-1,k)
        fl,fr=float(row['binary64_lower_w']),float(row['binary64_upper_w'])
        assert math.nextafter(fl,math.inf) == fr
        assert F(str(fl)) < theta <= F(str(fr))
        assert (int(v*D(str(fl))/p),int(v*D(str(fr))/p)) == (k-1,k)
        totals['positive_cuts'] += 1
        totals['decimal_below_exact_already_upper'] += F(dhi)<theta
        if row['postfee_accepts']=='True':
            totals['postfee_admissible_nearest'] += 1
            totals['cash_masked_admissible_nearest'] += row['changed_rows']=='0'
    assert totals == dict(positive_cuts=1047,decimal_below_exact_already_upper=604,
                          postfee_admissible_nearest=369,cash_masked_admissible_nearest=34)
print('threshold directions',len(intervals),dict(totals))

source_program = runpy.run_path(str(source / 'run.py'))
base_pins = json.loads((source / 'inputs.json').read_bytes())['base_inputs']
source_program['read_pinned'](root, base_pins)
forecast = root / 'research/mop_dynamic_policy/nominal_forecast_tape/result.json'
original_open = Path.open
def altered(path, *args, **kwargs):
    if path == forecast:
        with original_open(path, *args, **kwargs) as inp:
            return io.BytesIO(inp.read()+b' ')
    return original_open(path, *args, **kwargs)
with patch.object(Path,'open',altered):
    try:
        source_program['read_pinned'](root,base_pins)
    except ValueError as exc:
        assert 'SHA-256 mismatch:' in str(exc) and forecast.name in str(exc)
    else:
        raise AssertionError('mutated input passed hash gate')
print('edited forecast bytes rejected before parsing')

nominal_source = root / 'tools/s09/conditional_path_2020.py'
defn = next(node for node in ast.parse(nominal_source.read_bytes()).body
            if isinstance(node,ast.FunctionDef) and node.name=='nominal_orders')
exec(compile(ast.Module(body=[defn], type_ignores=[]),str(nominal_source),'exec'))
sens = runpy.run_path(str(source / 'sensitivity.py'))
witnesses = json.loads((output / 'witnesses.json').read_bytes())
cases = {(c['model'],c['day']): c for c in source_program['load'](root)}
expected_witnesses={'H':('2020-01-31','CUSIP.713448108',D(-1),D(0),D('134.92')),
                    'B':('2020-04-30','CUSIP.92343V104',D(-1),D(0),D('54.58')),
                    'M':('2020-01-31','CUSIP.92343V104',D(0),D(-1),D('56.47'))}
normalize = lambda rows: tuple((sid,D(qty),D(price)) for sid,qty,price in rows)
with localcontext(Context(prec=40)):
    for model,(signal,focus,before,after,limit) in expected_witnesses.items():
        witness = witnesses['first_at_n1_scale'][model]
        assert (witness['signal'],witness['security_id']) == (signal,focus)
        assert (D(witness['submitted_signed_before']),D(witness['submitted_signed_after'])) == (before,after)
        c = cases[model,signal]
        targets = c['targets']
        original = sens['packet'](c,targets,nominal_orders)
        changed = sens['packet'](c,targets|{focus:D(witness['new_weight'])},nominal_orders)
        assert original.submitted == c['submitted'] == normalize(witness['original_submitted'])
        assert changed.submitted == normalize(witness['changed_submitted'])
        remove = lambda rows: tuple(r for r in rows if r[0]!=focus)
        assert remove(original.submitted) == remove(changed.submitted)
        assert (focus,D(-1),limit) in (original if before else changed).submitted
        alt = c | {'reference_marks':c['reference_marks']|{focus:D('9999.99')}}
        alt['marks'] = sens['prices_at_signal'](alt)
        assert sens['packet'](alt,targets,nominal_orders) == original
        corrupted = c | {'holding_marks':c['holding_marks']|{focus:D('9999.99')}}
        corrupted['marks'] = sens['prices_at_signal'](corrupted)
        assert sens['packet'](corrupted,targets,nominal_orders).submitted != original.submitted
        no_cash = sens['packet'](c|{'cash':D(0)},targets,nominal_orders)
        assert no_cash.raw == original.raw and no_cash.scale == 0
        assert no_cash.submitted == tuple(r for r in original.submitted if r[1]<0)
        outside = next(key for key in c['held'] if key not in c['universe'])
        inadmissible = sens['allocation_verdict'](c,targets|{outside:D('0.00000000001')})
        assert inadmissible['ledger'] and not inadmissible['allocation']
        assert 'hard_name_cap' in inadmissible['allocation_reason']
        print(model, signal, focus, [str(before),str(after)], 'full package / mark priority / empty cash / exit cap')
print('no solver and no execution')
