"""Fast portable release integrity gate, standard library only, no fitting."""
from pathlib import Path
import json,hashlib,argparse
ROOT=Path(__file__).resolve().parents[2]
def sha(p):
    h=hashlib.sha256()
    with p.open('rb') as f:
        for b in iter(lambda:f.read(1048576),b''):h.update(b)
    return h.hexdigest()
def main():
    parser=argparse.ArgumentParser();parser.add_argument('--raw-required',action='store_true');args=parser.parse_args()
    m=json.loads((ROOT/'data/release_v1/manifest.json').read_text(encoding='utf8'))
    errors=[];checked=0
    entries=list(m['files'])
    if args.raw_required:
        entries+=json.loads((ROOT/m['raw_sources_manifest']).read_text(encoding='utf8'))['files']
    for e in entries:
        p=(ROOT/e['path']).resolve()
        if not p.is_relative_to(ROOT.resolve()) or not p.is_file():errors.append({'path':e['path'],'reason':'missing_or_outside_workspace'});continue
        if p.stat().st_size!=e['bytes'] or sha(p)!=e['sha256']:errors.append({'path':e['path'],'reason':'integrity_mismatch'})
        else:checked+=1
    for name,c in m['components'].items():
        if sha(ROOT/c['manifest'])!=c['sha256']:errors.append({'component':name,'reason':'component_manifest_mismatch'})
    assert m['models_fitted_in_this_task']==0 and not m['historical_first_vintage_proven'] and not m['complete_survivorship_free_market']
    print(json.dumps({'status':'PASS' if not errors else 'FAIL','checked_files':checked,'raw_required':args.raw_required,'errors':errors,'models_fitted':0}))
    raise SystemExit(bool(errors))
if __name__=='__main__':main()
