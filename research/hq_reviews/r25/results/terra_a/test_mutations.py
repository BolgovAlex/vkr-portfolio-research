#!/usr/bin/env python3
"""Corrupt derived results in temporary copies and require the author's checker to fail."""
import csv
import importlib.util
import shutil
import sys
import tempfile
from pathlib import Path

spec=importlib.util.spec_from_file_location('r25_verify',Path(__file__).with_name('verify_output.py'))
verify=importlib.util.module_from_spec(spec)
spec.loader.exec_module(verify)


def change(path, transform):
    with path.open(newline='',encoding='utf-8') as f:
        reader=csv.DictReader(f)
        fields=reader.fieldnames
        data=list(reader)
    transform(data)
    with path.open('w',newline='',encoding='utf-8') as f:
        writer=csv.DictWriter(f,fieldnames=fields,lineterminator='\n')
        writer.writeheader()
        writer.writerows(data)


def check(root,out):
    cases=(('execution.csv',lambda data:data[0].__setitem__('admissible_close_usd','0')),
           ('issues.csv',lambda data:data.pop()),
           ('r21_checks.csv',lambda data:data[0].__setitem__('status','STOP')))
    with tempfile.TemporaryDirectory() as td:
        for number,(name,alter) in enumerate(cases):
            target=Path(td)/str(number)
            shutil.copytree(out,target)
            change(target/name,alter)
            try:
                verify.check(root,target)
            except AssertionError:
                print('PASS detected',name)
            else:
                raise AssertionError('mutant accepted: '+name)


if __name__=='__main__':
    if len(sys.argv)!=3:
        raise SystemExit('usage: test_mutations.py REPOSITORY_ROOT OUTPUT')
    check(Path(sys.argv[1]).resolve(),Path(sys.argv[2]).resolve())
