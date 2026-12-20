#!/usr/bin/env python3
"""Verify only the fixed D21 input paths and revisions, without printing contents."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[2]
HERE=Path(__file__).resolve().parent
MANIFEST_SHA='3c39230fe80e24f863e21acd585078b5842ef76aa3827f3c3d76b7acee574f40'
HQ='0f0996079f8d9bc5ee94ebf046bf205b9603a185'
F4='f4da98e4de4762c7c074ca7e16f9c9c2bd2f9c95'
D21='research/individual_d21/'
ALLOWED={
 'allowlist':('8315a6dbc341373c38a12230cfd220138c7c2434',D21+'source_bindings.json'),
 'calendar':('f434111fe22c259a61ba0f2f3e01042a452af96c','data/release_v1/market_inputs/sessions.csv'),
 'claims':(F4,D21+'source_claims.csv'),
 'extra_attempts':(F4,D21+'attempts_extra.csv'),
 'nasdaq_attempts':('a8301b00f4ba37851b5fc3813082a91fdb23fc7f',D21+'nasdaq_attempts.json'),
 'new_sources':(F4,D21+'new_sources.json'),
 'prior_register':(HQ,'research/individual_d20/dividend_register.csv'),
 'prior_sources':(HQ,'research/individual_d20/source_registry.json'),
 'protocol':('95621bfbadcb7d17d6c0b8e1b5d17cad52d64bbc',D21+'PROTOCOL.md'),
 'queue':('4e4a029741f68c626d9d4da994c388840352b10f','research/hq_reviews/r16/terra_b.csv'),
 'task':(HQ,'research/hq_reviews/r16/HQ_REVIEW_R16.md'),
}


def main():
    raw=(HERE/'inputs.json').read_bytes()
    if hashlib.sha256(raw).hexdigest()!=MANIFEST_SHA:raise ValueError('input manifest hash')
    manifest=json.loads(raw)
    if set(manifest)!=set(ALLOWED):raise ValueError('input manifest keys')
    for key,(revision,path) in ALLOWED.items():
        pin=manifest[key]
        if pin.get('revision')!=revision or pin.get('path')!=path:raise ValueError('unauthorized input path')
        payload=subprocess.check_output(['git','show',revision+':'+path],cwd=ROOT)
        blob=subprocess.check_output(['git','rev-parse',revision+':'+path],cwd=ROOT,text=True).strip()
        if hashlib.sha256(payload).hexdigest()!=pin.get('sha256') or blob!=pin.get('git_blob') or len(payload)!=pin.get('bytes'):
            raise ValueError('input pin mismatch')
    print(json.dumps({'status':'PASS','pinned_inputs':len(ALLOWED)},sort_keys=True))


if __name__=='__main__':
    try:main()
    except (ValueError,KeyError,FileNotFoundError,subprocess.CalledProcessError):
        print('FAIL input verification',file=sys.stderr);sys.exit(1)
