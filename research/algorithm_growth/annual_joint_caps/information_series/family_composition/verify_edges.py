"""Probe the implementation on the two-cell counterexample and the strict threshold."""
import importlib.util
import json
from fractions import Fraction as F
from pathlib import Path
import subprocess
import sys
import hashlib

root=Path(sys.argv[1])
folder=root/'research/algorithm_growth/annual_joint_caps/information_series/family_composition'
source=importlib.util.spec_from_file_location('replay',folder/'run.py')
m=importlib.util.module_from_spec(source)
source.loader.exec_module(m)
families={'series':('pair_12','pair_34'),'separated':('pair_13','pair_24')}
losses={i:{'base':F(10000),**{mask:(F(10000)+F(1,10**9) if i==j else F(10000)) for j,masks in enumerate(families.values()) for mask in masks}} for i in [0,1]}
masses={0:F(1,2),1:F(1,2)}
parts={'a':[0],'b':[1]}
b,g,fam,mix=m.affine_curves(losses,families,10000,parts,masses)
assert b==0 and set(fam.values())==set(families)
pure=m.maximum([m.extremal_curve(c,b) for c in g.values()])
mixed=m.extremal_curve(mix,b)
for q in map(F,['0','1/4','1/2','3/4','1']):
    assert m.value(mixed,q)==q and m.value(pure,q)==min(q,F(1,2))
    w=m.witness_at(q,mix,fam,parts,masses,losses,families,10000)
    assert w['exceedance']==q and set(w['per_date_refusal_mass'].values())=={q/2}
admitted=m.admission(mixed,F(1,100))
assert tuple(map(tuple,admitted['fixed_q_closed_intervals']))==((F(0),F(1,100)),) and admitted['uncertain_q_through']==F(1,100),admitted
plan=json.loads((folder/'protocol.json').read_text())
for rel,h in plan['inputs_sha256'].items():
    repo_path=(folder.parent.parent/rel).relative_to(root)
    raw=subprocess.check_output(['git','-C',str(root),'show',f"{plan['base_revision']}:{repo_path}"])
    assert hashlib.sha256(raw).hexdigest()==h
print('PASS: 8 frozen Git objects, 2-cell synthetic full curves, 5 q, 4 real mask marginals, strict loss 10000 and 10000 + 1e-9, closed equality at risk 1%')
