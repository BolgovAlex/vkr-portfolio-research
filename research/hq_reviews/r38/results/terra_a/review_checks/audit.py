import json
import subprocess
import sys
import tempfile
from pathlib import Path
root=Path.cwd()
role=root/'research/hq_reviews/r38/results/terra_a'
module=role/'run.py'
locked_paths={root/p for p in ('research/hq_reviews/r35/inputs/limits.csv','research/hq_reviews/r35/inputs/books.csv','research/hq_reviews/r38/inputs/depth.csv','research/hq_reviews/r35/results/terra_a/frontier.py','research/hq_reviews/r37/results/terra_a/notional.py')}
with tempfile.TemporaryDirectory() as temp:
 out=Path(temp)/'out'
 sys.path.insert(0,str(role))
 import run
 opened=[]
 def audit(event,args):
  if event!='open' or not isinstance(args[0],str):return
  p=Path(args[0])
  if p.is_relative_to(root) and not p.is_relative_to(role):
   opened.append(p)
   assert p in locked_paths, p
 sys.addaudithook(audit)
 assert run.main(root,out)==0
 assert set(opened)==locked_paths and len(opened)==5
 assert {p.name for p in out.iterdir()}=={p.name for p in (role/'output').iterdir()}
 for p in out.iterdir(): assert p.read_bytes()==(role/'output'/p.name).read_bytes()
 print('Five and only five pinned paths outside role opened; all five artifacts byte-identical')
 done=json.loads((out/'status.json').read_text())
 test_root=Path(temp)/'bad_input'; first=test_root/'research/hq_reviews/r35/inputs/limits.csv'
 first.parent.mkdir(parents=True)
 canary=Path(temp)/'canary';canary.write_text('review test canary')
 forbidden=set()
 def audit_fixture(event,args):
  if event=='open' and isinstance(args[0],str):
   assert Path(args[0]) not in forbidden, ('read symlink target or alias',args[0])
 sys.addaudithook(audit_fixture)
 def check(n,reason):
  bad=Path(temp)/n;assert run.main(test_root,bad)==2
  assert [p.name for p in bad.iterdir()]==['status.json']
  status=json.loads((bad/'status.json').read_text())
  assert status['status']=='STOP' and reason in status['reason'],status
  for k in ('actual_depth','actual_first_price','actual_execution','slippage','FE','authorization',
            'r34_prior_price_exposure','new_optimization','new_trades','march_account','annual_path'):
   assert status[k]==done[k],(k,status)
 check('missing','unavailable')
 first.write_text('changed')
 check('wrong','SHA mismatch')
 first.unlink()
 first.symlink_to(canary)
 forbidden.update({canary,first})
 check('symlink','symlink')
 first.unlink()
 first.parent.rmdir()
 d=Path(temp)/'outside';d.mkdir()
 (d/'limits.csv').write_text('canary')
 first.parent.symlink_to(d,target_is_directory=True)
 forbidden.add(d/'limits.csv')
 check('parent_symlink','symlink')
 print('Missing, hash mismatch, file symlink and parent symlink all STOP before downstream reads with full R38 status')
