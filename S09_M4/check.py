"""Replay both independent checks, intersect all 440 integer conclusions."""
import argparse
import csv
from decimal import Decimal as D, localcontext
from fractions import Fraction as Q
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys

HERE=Path(__file__).resolve().parent


def need(test,key):
    if not test:
        raise ValueError(key)


def data(name):
    return json.loads((HERE/name).read_bytes())


def rows(name):
    return list(csv.DictReader(io.StringIO((HERE/name).read_bytes().decode('utf8'))))


def keyed(rs):
    mapping={(z['model'],z['signal'],z['security_id']):z for z in rs}
    need(len(mapping)==len(rs),'duplicate key')
    return mapping


def fixed(v,places=6):
    q=Q(v)
    with localcontext() as ctx:
        ctx.prec=60
        return format(D(q.numerator)/D(q.denominator),'.%df'%places)


def crosscheck():
    x,y=keyed(rows('lots.csv')),keyed(rows('review_lots.csv'))
    need(len(x)==440 and x.keys()==y.keys(),'population')
    for key,p in x.items():
        r=y[key]
        n=int(p['held'])
        need((p['rule'],p['quantity'],p['near_r15'],p['ticker'],p['held'])==
             (r['verdict'],r['lots'],r['prior'],r['ticker'],r['held']),key)
        need(int(r['archive'])==n+int(p['archive_raw']) and int(r['lots'])==n+int(p['control_raw']),key)
        need(('liquidation' if p['classification']=='LIQUIDATE' else p['face'])==r['group'],key)
        for col,kind in [('exact_delta','exact'),('binary_ratio_delta','binary'),('binary_text_delta','string')]:
            need((int(p[col]) if n else 0)+n==int(r[kind]),key)
        need(Q(p['shares_lower'])<=Q(r['upper_shares']) and
             Q(r['lower_shares'])<=Q(p['shares_upper']),key)
        if p['rule']=='HOLD':
            need(min(Q(p['margin_min']),Q(r['slack_lower']))>0 and n==int(p['quantity']),key)
        else:
            m=int(p['quantity'])
            need(p['rule']=='CELL' and m<=Q(p['shares_lower'])<=Q(p['shares_upper'])<m+1,key)
    return x


def calendar(x):
    output=[]
    for p in sorted(rows('packets.csv'),key=lambda p:(p['signal'],p['model']=='B')):
        m,d=p['model'],p['signal']
        lines=[r for k,r in x.items() if k[:2]==(m,d)]
        held=[r for r in lines if r['rule']=='HOLD']
        changes=[r for r in lines if r['archive_sent']!=r['control_sent']]
        need(len(changes)==int(p['changed_sent']) and p['status']=='PASS',d)
        def label(row):
            return row['ticker'] or row['security_id']
        output.append(dict(signal=d,model=m,keys=len(lines),positive=sum(int(r['held'])>0 for r in lines),
            exits=sum(r['classification']=='EXIT' for r in lines),holds=len(held),
            hold_names=' '.join(map(label,held)),
            outside_r15=' '.join(label(r) for r in held if not int(r['near_r15'])),
            cash_usd=fixed(p['cash']),archive_lines=p['archive_lines'],control_lines=p['control_lines'],
            changed_sent=len(changes),changes=' | '.join(
                '%s %s to %s'%(label(r),r['archive_sent'],r['control_sent']) for r in changes),
            control_cash_scaled=int(Q(p['control_scale'])<1),
            archive_reserve_usd=fixed(p['archive_sent_reserve']),
            control_reserve_usd=fixed(p['control_sent_reserve']),
            after_control_reserve_usd=fixed(p['control_remaining'])))
    buf=io.StringIO(newline='')
    writer=csv.DictWriter(buf,fieldnames=list(output[0]),lineterminator='\n')
    writer.writeheader()
    writer.writerows(output)
    return buf.getvalue().encode()


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--save-calendar',action='store_true',help='First save from checked rows only')
    args=parser.parse_args()
    if not args.save_calendar:
        for script in ('run.py','review.py','check_orders.py'):
            subprocess.run([sys.executable,'-I','-S','-B',str(HERE/script)],check=True)
    for name,h in data('outputs.json').items():
        need(hashlib.sha256((HERE/name).read_bytes()).hexdigest()==h,name)
    buf=calendar(crosscheck())
    if args.save_calendar:
        with (HERE/'calendar.csv').open('xb') as f:
            f.write(buf)
    need((HERE/'calendar.csv').read_bytes()==buf,'calendar')
    print('MATCH 440 author/reviewer keys and 24 packets',hashlib.sha256(buf).hexdigest())


if __name__=='__main__':
    main()
