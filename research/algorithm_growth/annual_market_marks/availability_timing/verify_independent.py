"""Independent XNYS schedule construction from official exchange holiday and early-close rules, no exchange_calendars import."""
import datetime as dt, json, statistics, sys
from pathlib import Path
from email.utils import parsedate_to_datetime
from collections import Counter
from zoneinfo import ZoneInfo
s=Path(sys.argv[1])/'research/algorithm_growth'
rows=json.load(open(s/'annual_market_marks/cta_result.json'))['daily_source_observations']
out=json.load(open(s/'annual_market_marks/availability_timing/result.json'))
scheduled=json.load(open(s/'auction_execution_holdout/protocol.json'))['scheduled_exec']
# https://www.nyse.com/trade/hours-calendars , Dec 31 2025-Dec 2 2026 interval
holidays={dt.date.fromisoformat('2026-'+i) for i in ['01-01','01-19','02-16','04-03','05-25','06-19','07-03','09-07','11-26']}
ny=ZoneInfo('America/New_York'); msk=ZoneInfo('Europe/Moscow')
date=dt.date(2025,12,31); ses=[]
while date<=dt.date(2026,12,2):
    if date.weekday()<5 and date not in holidays: ses.append(date)
    date+=dt.timedelta(days=1)
assert [r['date'] for r in rows]==[x.isoformat() for x in ses[:-1]]
types=Counter(); delays=[]; early_msk=[]; mod_pre_open=[]; capture_pre_open=[]; stats={}
for r,d,n in zip(rows,ses,ses[1:]):
    capture=dt.datetime.fromisoformat(r['source_archived_at_utc'])
    head=parsedate_to_datetime(r['source_last_modified']) if r['source_last_modified'] else None
    types[r['source_acquisition'],bool(head)]+=1
    early=dt.datetime.combine(d+dt.timedelta(days=1),dt.time(4),msk)
    assert early.astimezone(dt.timezone.utc).time()==dt.time(1)
    op=dt.datetime.combine(n,dt.time(9,30),ny)
    cl=dt.datetime.combine(d,dt.time(13 if d==dt.date(2026,11,27) else 16),ny)
    if head is not None:
        delays.append(int((head-cl).total_seconds()))
        if head<=op: mod_pre_open.append(d)
        if capture<=op: capture_pre_open.append(d)
        if head<=early: early_msk.append(d)
    stats[d]=(r['source_acquisition'],capture,head)
assert len(rows)==out['source_sessions']==231
assert types=={('public_https',True):197,('previous_local_capture',False):34}
assert (min(delays),statistics.median(delays),max(delays))==tuple(out['last_modified_seconds_after_close'][x] for x in ['min','median','max'])
assert len(mod_pre_open)==out['by_next_xnys_open']['last_modified']==196
assert capture_pre_open==[dt.date(2026,12,1)] and out['by_next_xnys_open']['direct_capture']==1
assert len(early_msk)==out['last_modified_by_0400_next_moscow_day']==0
aggregate=[0,0,0,0]
for ex, row in zip([d for d in scheduled if d<=rows[-1]['date']],out['scheduled_execution_comparison'],strict=True):
    e=dt.date.fromisoformat(ex); prior=ses[ses.index(e)-1]; cutoff=dt.datetime.combine(e,dt.time(15,45),ny)
    typ,cap,head=stats[prior]
    assert (row['execution_session'],row['previous_session'],row['comparison_cutoff_et'])==(ex,prior.isoformat(),cutoff.isoformat())
    assert row['direct_capture_by_cutoff']==(typ=='public_https' and cap<=cutoff)
    aggregate[0]+=1; aggregate[1]+=bool(head); aggregate[2]+=bool(head and head<=cutoff); aggregate[3]+=cap<=cutoff
assert aggregate==[12,6,6,0] and out['preceding_close_with_direct_capture_by_cutoff']==0
print('sessions',len(rows),'headers',len(delays),'local',len(rows)-len(delays),'min_med_max_delay_s',min(delays),statistics.median(delays),max(delays))
print('by_next_open_last_modified_capture',len(mod_pre_open),len(capture_pre_open),'heads_by_next_date_04MSK',len(early_msk))
print('scheduled_days_with_header_with_head_by_cutoff_with_any_capture_by_cutoff',*aggregate)
