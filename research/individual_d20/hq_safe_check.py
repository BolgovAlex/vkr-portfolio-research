#!/usr/bin/env python3
"""Run only the pinned HQ byte-check function on D20-authorized inputs."""
import ast
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
BASE='f434111fe22c259a61ba0f2f3e01042a452af96c'
ALLOWED={
    'ses':'data/release_v1/market_inputs/sessions.csv',
    'overlay':'research/s04_evidence_r3/cash/cash_overlay.csv',
}
def require(condition,message):
    if not condition:
        raise ValueError(message)

script=(HERE/'hq_verify.py').read_bytes()
manifest=(HERE/'hq_inputs.json').read_bytes()
require(hashlib.sha256(script).hexdigest()=='960d2923469fafc63d4114701f6eba3a17f01b6866d5e528ebd9a831789dc3a4','HQ script hash')
require(hashlib.sha256(manifest).hexdigest()=='725441219037b0193874d3c422363d31d53e12bdffb7e53af3b6531ebc8a2c73','HQ manifest hash')
parsed=ast.parse(script)
functions=[n for n in parsed.body if isinstance(n,ast.FunctionDef) and n.name in ('digest','checked')]
require([n.name for n in functions]==['digest','checked'],'HQ function list')
require(all(not n.decorator_list and not n.args.defaults and not n.args.kw_defaults for n in functions),'HQ function decorators or defaults')
namespace={'hashlib':hashlib}
exec(compile(ast.Module(body=functions,type_ignores=[]),'<pinned-hq-checked>','exec'),namespace)
pins=json.loads(manifest)['inputs']
with tempfile.TemporaryDirectory(prefix='d20_hq_') as name:
    tmp=Path(name)
    for key,path in ALLOWED.items():
        pin=pins[key]
        require(pin['path']==path,'HQ input path '+key)
        content=subprocess.check_output(['git','show',BASE+':'+pin['path']],cwd=ROOT)
        target=tmp/pin['path']; target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(content)
        require(namespace['checked'](tmp,pin)==content,'HQ checked output '+key)
        print('PASS HQ checked()',key,pin['sha256'])
print('HQ main skipped: portfolio books and strategy results are outside this task')
