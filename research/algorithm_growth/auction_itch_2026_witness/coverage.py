"""Aggregate directory, state and cross events against a pre-frozen analytical universe."""
from collections import Counter, defaultdict

CLOSE_NS = 16 * 3600 * 10**9


def evaluate(universe, events):
    by_symbol = defaultdict(list)
    by_locate = defaultdict(list)
    actions = defaultdict(list)
    q_by_symbol = defaultdict(list)
    q_by_locate = defaultdict(list)
    breaks = defaultdict(list)
    seen_sequences = set()
    for e in events:
        sequence = e['sequence']
        if sequence in seen_sequences:
            raise ValueError('duplicate event sequence')
        seen_sequences.add(sequence)
        kind = e['type']
        if kind == 'R':
            by_symbol[e['symbol']].append(e)
            by_locate[e['locate']].append(e)
        elif kind == 'H':
            actions[(e['symbol'],e['locate'])].append(e)
        elif kind == 'Q':
            q_by_symbol[e['symbol']].append(e)
            q_by_locate[e['locate']].append(e)
        elif kind == 'B':
            breaks[e['match_id']].append(e['sequence'])
        else:
            raise ValueError('unknown event type')
    rows = []
    for item in universe:
        symbol = item['ticker']
        directories = [r for r in by_symbol[symbol] if r['time_ns'] <= CLOSE_NS]
        keys = {(r['locate'],r['category'],r['authenticity']) for r in directories}
        row = {'ticker':symbol,'security_id':item['security_id'],'cusip':item['cusip'],
               'directory_status':'not_available_by_close' if by_symbol[symbol] else 'missing',
               'listing_status':'unknown','q_status':'not_assessed',
               'directory':None,'h_history_status':'not_assessed','last_h_by_1600':None,'crosses':[]}
        if not keys:
            rows.append(row)
            continue
        if len(keys)!=1:
            row['directory_status']='ambiguous'; rows.append(row); continue
        locate, category, authenticity = next(iter(keys))
        loc_keys = {(r['symbol'],r['category'],r['authenticity']) for r in by_locate[locate] if r['time_ns'] <= CLOSE_NS}
        if len(loc_keys)!=1:
            row['directory_status']='ambiguous'; rows.append(row); continue
        row['directory_status']='unique'
        first = min(directories,key=lambda r:r['sequence'])
        row['directory'] = {'locate':locate,'category':category,'authenticity':authenticity,
                            'first_sequence':first['sequence'],'first_time_ns':first['time_ns'],
                            'matching_r_messages':len(directories)}
        history = sorted(actions[(symbol,locate)],key=lambda h:h['sequence'])
        monotone = all(history[i]['time_ns'] <= history[i+1]['time_ns'] for i in range(len(history)-1))
        row['h_history_status'] = ('not_observed' if not history else 'monotone' if monotone else 'nonmonotone')
        by_close = [h for h in history if monotone and h['sequence']>first['sequence'] and first['time_ns']<=h['time_ns']<=CLOSE_NS]
        if by_close:
            h = by_close[-1]
            row['last_h_by_1600'] = {'state':h['state'],'reason':h['reason'],'time_ns':h['time_ns'],'sequence':h['sequence']}
        if not category.strip() or not category.isprintable() or authenticity not in ('P','T'):
            row['listing_status']='unknown'
        elif category not in ('Q','G','S'):
            row['listing_status']='not_nasdaq'
        elif authenticity!='P':
            row['listing_status']='not_production'
        else:
            row['listing_status']='nasdaq_production'
        candidates = {q['sequence']:q for q in q_by_symbol[symbol]+q_by_locate[locate]}
        crosses = sorted(candidates.values(),key=lambda q:q['sequence'])
        if not crosses:
            row['q_status']='missing'
        elif any(q['locate']!=locate or q['symbol']!=symbol for q in crosses):
            row['q_status']='ambiguous_key'
        elif len(crosses)>1:
            row['q_status']='multiple'
        else:
            q=crosses[0]
            if q['sequence']<=first['sequence'] or q['time_ns']<first['time_ns']:
                row['q_status']='directory_not_known_at_q'
            elif q['match_id'] in breaks:
                row['q_status']='matching_b'
            elif q['price_raw_1e4']==0 or q['shares']==0:
                row['q_status']='zero_price_or_volume'
            else:
                row['q_status']='positive'
        for q in crosses:
            eligible = [h for h in history if monotone and q['symbol']==symbol and q['locate']==locate and first['sequence']<h['sequence']<q['sequence'] and first['time_ns']<=h['time_ns']<=q['time_ns']]
            latest = max(eligible,key=lambda h:h['sequence']) if eligible else None
            state = None if latest is None else {'state':latest['state'],'reason':latest['reason'],
                                                   'time_ns':latest['time_ns'],'sequence':latest['sequence']}
            row['crosses'].append({'sequence':q['sequence'],'locate':q['locate'],'symbol':q['symbol'],
                                   'time_ns':q['time_ns'],'shares':q['shares'],'price_raw_1e4':q['price_raw_1e4'],
                                   'match_id':q['match_id'],'matching_b_seen':q['match_id'] in breaks,
                                   'matching_b_sequences':breaks.get(q['match_id'],[]),
                                   'last_h_before_q':state})
        rows.append(row)
    listings = [r for r in rows if r['listing_status']=='nasdaq_production']
    directories = Counter(r['directory_status'] for r in rows)
    listing_counts = Counter(r['listing_status'] for r in rows)
    q_counts = Counter(r['q_status'] for r in listings)
    summary = {'analytical_candidates':len(rows),
               'directory_status_counts':{k:directories[k] for k in ('unique','missing','ambiguous','not_available_by_close')},
               'listing_status_counts':{k:listing_counts[k] for k in ('nasdaq_production','not_nasdaq','not_production','unknown')},
               'q_status_counts_among_nasdaq_production':{k:q_counts[k] for k in ('positive','zero_price_or_volume','missing','matching_b','multiple','ambiguous_key','directory_not_known_at_q')},
               'nasdaq_production_denominator':len(listings)}
    return {'summary':summary,'rows':rows}
