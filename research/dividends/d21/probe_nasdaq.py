#!/usr/bin/env python3
"""Verify already-published probe receipts, no further network access."""
import argparse
import csv
import hashlib
import json
from pathlib import Path

HERE=Path(__file__).resolve().parent
QUEUE_SHA='39bbeb0c0f16494ffaacc4c2f2c86285cd2c80d915a7afe886846926d7e39eb5'
PRIORITY={'DG','BR','ATO','AJG'}


def main():
    p=argparse.ArgumentParser();p.add_argument('--verify',action='store_true');p.add_argument('--probe',action='store_true')
    args=p.parse_args()
    if args.probe or not args.verify:
        raise ValueError('Live probe disabled after source-filter incident')
    data=(HERE/'queue.csv').read_bytes()
    if hashlib.sha256(data).hexdigest()!=QUEUE_SHA:raise ValueError('queue hash')
    with (HERE/'queue.csv').open(newline='',encoding='utf-8-sig') as f:rows=list(csv.DictReader(f))
    expected={r['symbol'] for r in rows}-PRIORITY
    receipts=json.loads((HERE/'nasdaq_attempts.json').read_text())
    if {r['symbol'] for r in receipts}!=expected or len(receipts)!=len(expected):raise ValueError('attempt keys')
    if any(r['state']!='UNAVAILABLE' or r['error']!='TIMEOUT' or r['facts'] for r in receipts):raise ValueError('unexpected receipt')
    print(json.dumps({'status':'PASS','ticker_attempts':len(receipts),'timeouts':len(receipts),'network_requests':0},sort_keys=True))


if __name__=='__main__':main()
