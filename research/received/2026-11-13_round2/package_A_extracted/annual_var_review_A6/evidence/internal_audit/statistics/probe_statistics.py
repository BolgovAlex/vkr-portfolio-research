"""Read-only internal audit probes against frozen A5; no benchmarks."""
import hashlib
import itertools
import json
import math
import pathlib
import sys

import numpy as np
import scipy
from scipy.stats import binom

ROOT = pathlib.Path('/workspace/scratch/187c6f5dfcf2/annual_var_prototype')
OUT = pathlib.Path('/workspace/scratch/187c6f5dfcf2/a6_audit_tmp/statistics')
sys.path.insert(0, str(ROOT))
from annual_risk.generation import synthetic_joint_paths, stationary_bootstrap_paths
from annual_risk.risk import empirical_var, quantile_interval, exceedance_upper_bound, summarize_risk


def clean(x):
    if isinstance(x, np.ndarray):
        return clean(x.tolist())
    if isinstance(x, dict):
        return {k: clean(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [clean(v) for v in x]
    if isinstance(x, np.generic):
        return clean(x.item())
    if isinstance(x, float) and not math.isfinite(x):
        return '+infinity' if x > 0 else '-infinity' if x < 0 else 'nan'
    return x


output = {'environment': {'python':sys.version.split()[0], 'numpy':np.__version__, 'scipy':scipy.__version__}}

# Invalidity must not depend on the units/scale of the covariance matrix.
cov_cases = []
for name, covariance in [
    ('negative_variance_unit', np.array([[-1.0]])),
    ('negative_variance_small', np.array([[-1e-13]])),
    ('indefinite_unit', np.array([[1., 2.], [2., 1.]])),
    ('indefinite_small', np.array([[1e-13, 2e-13], [2e-13, 1e-13]])),
    ('asymmetric_small', np.array([[1e-16, 0.], [1e-15, 1e-16]])),
    ('zero_psd', np.zeros((2,2))),
    ('rank_one_psd', np.array([[1e-4, 1e-4], [1e-4, 1e-4]])),
]:
    row = {'name':name, 'input':covariance, 'eigenvalues_of_symmetric_part':np.linalg.eigvalsh((covariance+covariance.T)/2)}
    try:
        paths = synthetic_joint_paths(1,20,np.zeros(len(covariance)),covariance,42)
        row.update(accepted=True, max_deviation_from_one=float(np.max(np.abs(paths-1))))
    except ValueError as exc:
        row.update(accepted=False, exception=str(exc))
    cov_cases.append(row)
output['covariance_cases'] = cov_cases

# Independent finite-support enumeration: compute probabilities of samples
# directly, call the public CI once per sample histogram, and count coverage.
# Three atoms include both strict jumps and quantiles exactly at a CDF boundary.
support = np.array([-5., 10., 25.])
probs = np.array([.25, .5, .25])
coverage_rows = []
for n, alpha, confidence in itertools.product([1,5,12], [.1,.25,.5,.75,.9], [.8,.95,.999]):
    q = support[np.argmax(np.cumsum(probs)>=alpha)]
    coverage = 0.
    total = 0.
    for n0 in range(n+1):
        for n1 in range(n-n0+1):
            n2 = n-n0-n1
            multiplicity = math.factorial(n)//(math.factorial(n0)*math.factorial(n1)*math.factorial(n2))
            probability = multiplicity*probs[0]**n0*probs[1]**n1*probs[2]**n2
            values = np.repeat(support,[n0,n1,n2])
            lo, hi = quantile_interval(values,alpha,confidence)
            total += probability
            if lo <= q <= hi:
                coverage += probability
    assert abs(total-1)<1e-12
    assert coverage+1e-12>=confidence
    coverage_rows.append({'n':n,'alpha':alpha,'confidence':confidence,'quantile':q,'coverage':coverage})
output['atomic_quantile_coverage'] = coverage_rows

extreme_rows = []
for alpha, confidence in itertools.product([np.nextafter(0.,1.),1e-300,1e-16,.5,np.nextafter(1.,0.)], [np.nextafter(0.,1.),.95,np.nextafter(1.,0.)]):
    extreme_rows.append({'alpha':alpha,'confidence':confidence,'n':3,'ci':quantile_interval([1,2,3],alpha,confidence)})
output['quantile_extreme_inputs'] = extreme_rows

cp_rows = []
for n, confidence, p in itertools.product([1,10,100], [.8,.95,.999], [.001,.01,.05,.1,.5,.9,.999]):
    upper = np.array([exceedance_upper_bound(k,n,confidence) for k in range(n+1)])
    coverage = float(binom.pmf(np.arange(n+1),n,p)[upper>=p].sum())
    assert coverage+1e-12>=confidence
    cp_rows.append({'n':n,'confidence':confidence,'true_p':p,'coverage':coverage})
output['cp_exact_binomial_coverage'] = cp_rows
output['cp_zero_count_threshold'] = [
    {'n':n,'upper':exceedance_upper_bound(0,n,.95),'confirmed_at_alpha_95':summarize_risk(np.zeros(n),.95,10.,.95).model_limit_confirmed}
    for n in [58,59]
]

# Strict >L admits equality; negative losses retain their sign.
output['strict_atom_sign_cases'] = [
    {'losses':[-5.,10.,10.,11.],'alpha':alpha,'summary':summarize_risk([-5.,10.,10.,11.],alpha,10.,.95).to_dict()}
    for alpha in [.75,np.nextafter(.75,1.)]
]

# Recompute statistics directly from saved arrays, without replaying any paths.
saved_report = json.loads((ROOT/'results/demo_report.json').read_text())
saved = np.load(ROOT/'results/simulation_losses.npz')
saved_rows=[]
for f, losses in zip(saved['candidate_fractions'], saved['selection_losses']):
    # alpha=.9; rational ceil(9*n/10) gives the generalized-inverse order.
    independent_var=float(np.sort(losses)[(9*len(losses)+9)//10-1])
    reported=next(x['empirical_var'] for x in saved_report['selection']['candidates'] if x['risky_fraction']==f)
    assert independent_var==reported
    saved_rows.append({'fraction':f,'n_paths':len(losses),'order_statistic_var':independent_var,'reported_var':reported})
validation=saved['validation_losses']
computed=summarize_risk(validation,.9,80.,.95).to_dict()
assert computed==saved_report['validation']['summary']
output['saved_arrays']={'selection':saved_rows,'validation_recomputed_summary':computed,'all_validation_fields_match_report':True,
    'shapes':{k:list(saved[k].shape) for k in saved.files}}

# Generate only cheap path arrays; preserve original simulation/timing evidence.
config=saved_report['configuration']
seeds=np.random.SeedSequence(config['seed']).spawn(4)
history=synthetic_joint_paths(1,config['synthetic_history_rows'],config['mean_daily_log_returns'],config['daily_log_return_covariance'],seeds[0])[0]
hash_rows=[]
for name,n,seed in [('selection',saved_report['selection']['n_paths'],seeds[1]),('validation',saved_report['validation']['n_paths'],seeds[2])]:
    batch=stationary_bootstrap_paths(history,n,config['horizon_steps'],config['mean_block_length'],seed)
    observed=hashlib.sha256(np.ascontiguousarray(batch.paths).tobytes()).hexdigest()
    expected=saved_report['random_streams'][name+'_path_sha256']
    assert observed==expected
    hash_rows.append({'sample':name,'observed':observed,'expected':expected,'matches':True})
output['cheap_path_hash_reproduction']=hash_rows

# For centered row values, stationary bootstrap's transition law implies
# lag-1 covariance is (1-1/mean_block_length) times CIRCULAR sample covariance.
# This is an exact algebraic property of the generator, not a fitted claim.
x=np.array([-3.,-1.,1.,3.])
r=.125
m=len(x)
transition=r*np.ones((m,m))/m+(1-r)*np.roll(np.eye(m),1,axis=1)
lag1=float(np.sum(x[:,None]*x[None,:]*transition)/m)
circular=float(np.mean(x*np.roll(x,-1)))
output['bootstrap_temporal_law']={'history_centered':x,'restart_probability':r,'transition_matrix':transition,
    'circular_lag_1_covariance':circular,'bootstrap_lag_1_covariance':lag1,'formula_value':(1-r)*circular,
    'first_future_row_distribution':'uniform over fixed library, independent of last warmup index',
    'note':'asset synchrony is exact; temporal dependence is changed by random restarts and circular seams'}

OUT.mkdir(parents=True,exist_ok=True)
(OUT/'probe_results.json').write_text(json.dumps(clean(output),indent=2,ensure_ascii=False,allow_nan=False)+'\n')
print(json.dumps({'covariance_cases':clean(cov_cases),'atomic_coverage_cases':len(coverage_rows),
    'cp_coverage_cases':len(cp_rows),'saved_statistics_match':True,'path_hashes_match':True,
    'output':str(OUT/'probe_results.json')},indent=2))
