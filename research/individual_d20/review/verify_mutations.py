# Independent reviewer mutation tests, supplied by /root/d20_independent_review
import copy, importlib.util, json, pathlib
if not __debug__:
    raise RuntimeError('Assertions must be enabled')
p = pathlib.Path('research/individual_d20')
spec = importlib.util.spec_from_file_location('d20verify', p/'verify.py')
v = importlib.util.module_from_spec(spec)
spec.loader.exec_module(v)
q = v.read_csv((p/'terra_b_2020.csv').read_bytes())
e = v.read_csv((p/'evidence_input.csv').read_bytes())
g = json.loads((p/'source_registry.json').read_text())
d = v.check_manifest(json.loads((p/'input_manifest.json').read_text()))
out, _, _ = v.build(q, e, g, d)
def rejected(caption, fn):
    try:
        fn()
    except ValueError as exc:
        print('REJECTED', caption, exc)
    else:
        raise AssertionError(caption)
for caption, symbol, fields in [
    ('early issuer payment', 'AJG', {'issuer_paid_date':'2020-11-18'}),
    ('different event paid source wrong issuer', 'GILD', {'issuer_paid_date':'2020-12-30','issuer_paid_source':'ajg_10k'}),
    ('promote ordinary company release to paid fact', 'GILD', {'issuer_paid_date':'2020-12-30','issuer_paid_source':'gild_press'}),
    ('reverse record and declaration', 'RSG', {'record_date':'2020-01-03','declared':'2021-01-14'}),
    ('cross-account payment masquerades as issuer payment', 'AJG', {'issuer_paid_source':'id_mdlz'}),
    ('CAG duplicate', 'CAG', {}),
    ('T double scaling', 'T', {'gross_usd':'0.68848'}),
    ('unverified GILD board date promoted', 'GILD', {'declared':'2020-10-26'}),
]:
    x = copy.deepcopy(e)
    row = next(z for z in x if z['symbol'] == symbol)
    row.update(fields)
    if caption == 'CAG duplicate':
        x[-1] = row.copy()
    def check_inputs():
        v.validate(q, x)
        v.build(q, x, g, d)
    rejected(caption, check_inputs)
base = next(x for x in out if x['symbol'] == 'COST')
for caption, edits, mutate in [
    ('foreign-account', {'account_credit_scope':'OTHER_ACCOUNT','account_credit_source':'id_mdlz','account_credit_date_time':'2020-11-14T06:00:00-05:00'}, False),
    ('early-credit', {'account_credit_scope':'RESEARCH_ACCOUNT','account_credit_source':'id_mdlz','account_credit_date_time':'2020-11-10T06:00:00-05:00'}, False),
    ('unsupported-scope-label', {'account_credit_scope':'RESEARCH_ACCOUNT','account_credit_source':'id_mdlz','account_credit_date_time':'2020-11-13T06:00:00-05:00'}, True),
    ('unsupported-advance-label', {'account_credit_scope':'RESEARCH_ACCOUNT','account_credit_source':'id_mdlz','account_credit_date_time':'2020-11-10T06:00:00-05:00','account_credit_basis':'BROKER_ADVANCE_WITH_DOCUMENT'}, True),
]:
    a = dict(base, **edits)
    b = copy.deepcopy(g)
    if mutate:
        next(x for x in b if x['id']=='id_mdlz')['scope'] = 'VERIFIED_RESEARCH_ACCOUNT_STATEMENT'
    rejected(caption, lambda: v.validate_account_fact(a,b))
for field in ('account_credit_date_time','withholding_and_currency_conversion','available_amount','available_currency','available_date_time','available_timezone'):
    assert all(r[field]=='UNKNOWN' for r in out), field
gild=next(r for r in out if r['symbol']=='GILD')
assert (gild['declaration_date'],gild['provider_declaration_date'],gild['document_publication_date'])==('UNKNOWN','2020-10-26','2020-10-28')
print('PASS: 12 independent mutations rejected; GILD status and 50 unknown account amounts and times verified')
