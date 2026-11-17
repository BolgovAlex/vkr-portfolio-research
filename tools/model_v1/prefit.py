"""Record the protocol and a no-fit preflight before any experiment runners."""
from common import PROTOCOL, RESEARCH, ROOT, dump, load_context, make_fold, sha, utc_now

def main():
    dest = RESEARCH/'prefit_freeze.json'
    if dest.exists():
        raise FileExistsError('Prefit freeze already exists')
    ctx = load_context()
    audits = [make_fold(ctx,entry['year']).audit for entry in ctx.schedule]
    paths = ['common.py','baseline.py','ranking.py','neural.py','stacking.py','prefit.py']
    dump(dest,{'id':ctx.config['id'],'frozen_at_utc':utc_now(),'fits_before_freeze':0,
        'protocol_sha256':sha(PROTOCOL),'inputs':ctx.hashes,'folds':audits,
        'core_code':{f'tools/model_v1/{name}':sha(ROOT/'tools/model_v1'/name) for name in paths}})
    print(dest)
    print([(r['year'],r['training_dates'],r['prediction_rows']) for r in audits])

if __name__ == '__main__':
    main()
