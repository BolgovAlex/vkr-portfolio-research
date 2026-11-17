"""Verify saved iteration artifacts without refitting or regenerating studies."""
from pathlib import Path
import hashlib
import json

ROOT=Path(__file__).resolve().parents[1]
MANIFESTS=[
    'research/iterations/data_identity_20261117/run_manifest.json',
    'research/iterations/data_identity_20261117/supplement_manifest.json',
    'research/iterations/data_identity_20261117/review_r2_manifest.json',
    'research/iterations/fundamentals_20261117/delivery_manifest.json',
    'data/validated_pilot/manifest.json',
    'research/iterations/fund_models_20261117/delivery_manifest.json',
    'research/iterations/i2_resolution_20261117/delivery_manifest.json',
    'research/iterations/data_bottlenecks_20261117/delivery_manifest.json',
    'research/iterations/model_families_20261117/delivery_manifest.json',
    'research/iterations/methods_diagnosis_20261117/delivery_manifest.json',
    'research/iterations/missingness_20261117/delivery_manifest.json',
]


def main():
    errors=[];checked=set()
    for name in MANIFESTS:
        manifest=json.loads((ROOT/name).read_text(encoding='utf8'))
        for entry in manifest['files']:
            p=(ROOT/entry['path']).resolve()
            if not p.is_relative_to(ROOT.resolve()) or not p.is_file():
                errors.append({'file':entry['path'],'reason':'missing or outside root'});continue
            if p.stat().st_size!=entry['bytes'] or hashlib.sha256(p.read_bytes()).hexdigest()!=entry['sha256']:
                errors.append({'file':entry['path'],'reason':'integrity mismatch','manifest':name})
            else:checked.add(entry['path'])
    report=json.loads((ROOT/'runs/accounting_risk_bridge/report.json').read_text(encoding='utf8'))
    for name,expected in report['code_sha256'].items():
        if hashlib.sha256((ROOT/name).read_bytes()).hexdigest()!=expected:
            errors.append({'file':name,'reason':'I1 code mismatch'})
        else:checked.add(name)
    for suite in report['tests']:
        log=(ROOT/'runs/accounting_risk_bridge'/suite['log']).read_text(encoding='utf8')
        if suite['exit_code']!=0 or f"Ran {suite['tests']} tests" not in log or '\nOK' not in log:
            errors.append({'suite':suite['suite'],'reason':'failed I1 suite'})
    result={'status':'failed' if errors else 'passed','checked_files':len(checked),'I1_tests':report['total_tests'],'errors':errors,'scope':'Integrity of saved iterations and actual I1 execution logs; no model fits or full nominal price admission'}
    print(json.dumps(result));return bool(errors)


if __name__=='__main__':raise SystemExit(main())
