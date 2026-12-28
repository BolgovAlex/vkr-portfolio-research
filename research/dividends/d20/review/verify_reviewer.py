# Independent reviewer script, supplied by /root/d20_independent_review
import collections, csv, gzip, hashlib, html, io, json, pathlib, re, subprocess
from decimal import Decimal as D
if not __debug__:
    raise RuntimeError('Assertions must be enabled')
p = pathlib.Path('research/dividends/d20')
sources = pathlib.Path('../private/sources')
def git(rev, path):
    return subprocess.check_output(['git', 'show', rev + ':' + path])
def digest(raw):
    return hashlib.sha256(raw).hexdigest()
def csv_rows(raw):
    return csv.DictReader(io.StringIO(raw.decode('utf-8-sig')))
pins = json.loads((p/'input_manifest.json').read_text())
raw = {k: git(x['git_revision'], x['path']) for k, x in pins.items()}
for k, x in pins.items():
    assert digest(raw[k]) == x['sha256'], k
    if x.get('git_blob'):
        blob = subprocess.check_output(['git','rev-parse',x['git_revision']+':'+x['path']],text=True).strip()
        assert blob == x['git_blob'], k
assert raw['queue'] == (p/'terra_b_2020.csv').read_bytes() == git('e840b62', 'research/individual_d20/terra_b_2020.csv')
q = {(r['symbol'],r['ex_date']):r for r in csv_rows(raw['queue'])}
reg = list(csv_rows((p/'dividend_register.csv').read_bytes()))
assert len(q) == len(reg) == len({(r['security_id'],r['ex_date']) for r in reg}) == 50
assert {(r['security_id'],r['ex_date']) for r in q.values()} == {(r['security_id'],r['ex_date']) for r in reg}
assert all(r['account_credit_date_time'] == r['available_date_time'] == 'UNKNOWN' for r in reg)
assert collections.Counter(r['source_grade'].split('_')[0] for r in q.values()) == {'two':33,'exchange':14,'issuer':3}
provider = collections.defaultdict(list)
for r in csv_rows(gzip.decompress(raw['events'])):
    k = (r['source_symbol'],r['event_date'])
    if k in q and r['event_type'] == 'dividends':
        provider[k].append(r)
assert set(provider)==set(q) and all(len(v)==1 for v in provider.values())
raw_diff, legacy_diff = set(), set()
for k, (r,) in provider.items():
    model = D(q[k]['model_usd_per_share'])
    if D(r['provider_amount']) != model: raw_diff.add(k)
    if abs(D(r['nominal_amount']) - model) > D('0.00000005'): legacy_diff.add(k)
assert (len(raw_diff),len(legacy_diff),len(raw_diff | legacy_diff)) == (14,11,15)
assert legacy_diff-raw_diff == {('T','2020-10-08')}
assert q[('CAG','2020-08-03')]['model_usd_per_share']=='0.2125'
assert q[('T','2020-10-08')]['model_usd_per_share']=='0.52'
for r in csv_rows(raw['dividend_terms']):
    k = (r['source_symbol'],r['event_date'])
    if k in [('MRK','2020-06-12'),('MRK','2020-12-14')]:
        out = next(z for z in reg if (z['symbol'],z['ex_date']) == k)
        assert [out[z] for z in ('record_date','scheduled_pay_date','gross_per_historical_share')] == [r[z] for z in ('record_date','pay_date','amount_or_ratio')]
mdlz = [r for r in json.loads(raw['nasdaq_MDLZ'])['data']['dividends']['rows'] if r['exOrEffDate']=='12/30/2020']
assert len(mdlz)==1 and [mdlz[0][z] for z in ('declarationDate','recordDate','paymentDate','amount','currency','type')] == ['12/02/2020','12/31/2020','01/14/2021','$0.315','USD','Cash']
proofs = {'wmt_paid':r'April 6, 2020, June 1, 2020, and September 8, 2020 were paid as scheduled','cag_10q':r'On September 3, 2020, the Company paid a quarterly dividend payment of \$0\.2125','es_10q':r'\$0\.5675 per share, which was paid on September 30, 2020','cost_paid_10q':r'\$\s?0\.70 per share, which was paid on November 13, 2020','ajg_10k':r'On December 18, 2020, we paid a fourth quarter dividend of \$0\.45'}
assert collections.Counter(r['issuer_paid_source'] for r in reg if r['issuer_paid_date']!='UNKNOWN') == {'wmt_paid':3,'cag_10q':1,'es_10q':1,'cost_paid_10q':1,'ajg_10k':1}
for name, pattern in proofs.items():
    text = ' '.join(html.unescape(re.sub(r'<[^>]+>', ' ', (sources/name).read_text(errors='replace'))).split())
    assert re.search(pattern,text,re.I), name
assert {r['symbol']:(r['scheduled_pay_date'],r['next_trading_session_after_sunday'],r['issuer_paid_date']) for r in reg if r['symbol'] in ('FE','D')} == {'FE':('2020-03-01','2020-03-02','UNKNOWN'),'D':('2020-12-20','2020-12-21','UNKNOWN')}
verified=0
for r in json.loads((p/'source_registry.json').read_text()):
    if r.get('local_raw_name') and r.get('sha256','UNKNOWN')!='UNKNOWN':
        payload=(sources/r['local_raw_name']).read_bytes()
        assert digest(payload)==r['sha256'] and len(payload)==r['bytes'],r['id']
        verified+=1
print('PASS',len(pins),'pins;',len(reg),'rows; 14 raw / 11 legacy / 15 union; 7 issuer payments; 0 account credits;',verified,'external hashes')
