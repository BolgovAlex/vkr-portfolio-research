"""Независимый контроль ключей S48 и допуска из синтетических входов."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
from copy import deepcopy
import csv
from datetime import date
from decimal import Decimal
import gzip
from hashlib import sha256
from io import BytesIO, StringIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile


OCTOBER = '2023-09-29'
LAST = '2025-12-31'
TERMINAL = '2026-02-02'
BASE = '52eccb6e5ba5ddfc6cc4f99d61e6c4b3b8130b2a'
CTA_ZIPS = ('VKR_S01_OCT23_FUND_PRICE_SOURCES_2026-11-30.zip',
            'VKR_S01_KRS_QUARTERLY_ANCHORS_SOURCES_2026-11-30.zip',
            'VKR_S08_ANNUAL_CTA_2026-12-02.zip',
            'VKR_S01_KRS_HOLDINGS_SOURCES_2026-11-30.zip')


def rows(path):
    if path.suffix == '.gz':
        with gzip.open(path, 'rt', encoding='utf-8-sig', newline='') as stream:
            return list(csv.DictReader(stream))
    with path.open(encoding='utf-8-sig', newline='') as stream:
        return list(csv.DictReader(stream))


def unique(records, *fields):
    result = {tuple(row[name] for name in fields): row for row in records}
    assert len(result) == len(records), fields
    return result


def doc(path):
    return json.loads(path.read_bytes())


def memberships(repo, calendar):
    import pandas as pd
    from tools.data_foundation import m02_reserved_cfo_crosscheck as cfo
    from tools.data_foundation import m02_reserved_join as joint

    root = repo / 'research/completion'
    _, source, _ = cfo.run(cfo.SOURCES)
    early_accounts = unique(list(csv.DictReader(StringIO(source))), 'signal_date', 'security_id')
    early_prices = {
        (signal, issue)
        for signal, issue, present in pd.read_parquet(
            joint.ANCHORS, columns=['signal_date', 'security_id', 'signal_nominal_and_window']
        ).itertuples(index=False, name=None) if present
    }
    late_path = root / 'm02_reserved_late_supplement/metadata_candidates.parquet'
    assert sha256(late_path.read_bytes()).hexdigest() == '907dcb7cbd5b894da25995d15983c76abb98b685194c63921244a7a46b0f10f1'
    late = pd.read_parquet(late_path, columns=['signal_date', 'security_id', 'joint_cfo_and_nominal_253'])
    assert not late.duplicated(['signal_date', 'security_id']).any()
    qualified = early_prices & {key for key, row in early_accounts.items()
                                if row['status'] == 'observed_asof_in_saved_snapshot'}
    qualified |= {(signal, issue) for signal, issue, present in late.itertuples(index=False, name=None) if present}
    primary_s02 = pd.read_parquet(repo / 'research/data_foundation/s02/admissions.parquet', columns=[
        'signal_date', 'security_id', 'ticker', 'signal_at_utc', 'ticker_known_at_utc', 'cusip_known_at_utc'])
    dated = primary_s02.loc[primary_s02.signal_date.astype(str).isin(calendar)].copy()
    assert dated.ticker_known_at_utc.le(dated.signal_at_utc).all()
    assert dated.cusip_known_at_utc.le(dated.signal_at_utc).all()
    assert not dated.duplicated(['signal_date', 'security_id']).any()
    known_symbols = {(row.signal_date.strftime('%Y-%m-%d'), row.security_id): row.ticker for row in dated.itertuples()}
    assert qualified <= known_symbols.keys()
    rosters = {signal: {issue: ticker for (s, issue), ticker in known_symbols.items() if s == signal}
               for signal in calendar}
    pools = {signal: {issue for s, issue in qualified if s == signal} for signal in calendar}
    return rosters, pools


def read_calendar(repo):
    import exchange_calendars as xcals

    root = repo / 'research/completion'
    released = rows(root / 'm06_reserved_release_review/by_month.csv')
    frozen = doc(root / 's01_48_source_admission/price_calendar.json')['sessions_by_signal']
    dates = rows(root / 's01_calendar_evidence/calendar.csv')
    plan = doc(root / 's01_terminal_boundary/protocol.json')
    b = plan['last_interval']
    assert [(r['signal_date'], r['scheduled_trade_date']) for r in released] == [
        (r['signal'], r['opening']) for r in dates]
    assert b['signal'] == LAST and b['terminal_mark'] == TERMINAL and b['terminal_mark_kind'] == 'closing_nav'
    assert b['additional_signal'] is b['forced_liquidation'] is False
    market = xcals.get_calendar('XNYS')
    by_signal = {}
    for i, row in enumerate(dates):
        start = row['opening']
        end = dates[i + 1]['opening'] if i + 1 < len(dates) else TERMINAL
        sessions = list(market.sessions_in_range(start, end).strftime('%Y-%m-%d'))
        assert row['ending_mark'] == end and sessions == frozen[row['signal']]
        by_signal[row['signal']] = sessions
    assert len(dates) == 48 and len(by_signal[LAST]) == 21
    return by_signal


def dated_routes(base, rosters, calendar):
    known = doc(base / 's01_identity_continuity/listings.json')
    aliases = doc(base / 's01_48_source_admission/cta_aliases.json')
    retired = doc(base / 's01_48_source_admission/retired_issue_evidence.json')['issues']
    result = {}
    code = {'XNYS': 'NYSE', 'XNAS': 'NASDAQ'}
    for signal, sessions in calendar.items():
        counts = Counter(rosters[signal].values())
        for day in sessions:
            routes = {}
            for issue, ticker in rosters[signal].items():
                if counts[ticker] != 1 or issue in retired and day >= retired[issue]['first_session_with_successor']:
                    continue
                venue = None
                if issue in known:
                    ticker, venue = known[issue]['initial']
                    for event in known[issue]['transfers']:
                        if event['announced'] < signal and event['effective'] <= day:
                            ticker, venue = event['listing']
                elif issue in aliases:
                    alias = aliases[issue]
                    assert ticker in alias['roster_symbols']
                    ticker, venue = alias['cta_symbol'], alias['mic']
                routes[issue] = (ticker, code.get(venue))
            symbols = Counter(ticker for ticker, _ in routes.values())
            result[signal, day] = {issue: (ticker, venue) for issue, (ticker, venue) in routes.items()
                                   if symbols[ticker] == 1}
    return result


def direct_cta(body, symbols, session):
    source = BytesIO(body)
    banner = b' '.join(source.readline().strip().split()).replace(b' 0', b' ')
    day = date.fromisoformat(session)
    assert f'{day:%b} {day.day} '.encode() in banner
    names = next(csv.reader([source.readline().decode('ascii')]))
    index = {name: n for n, name in enumerate(names)}
    old = 'MsgCat' in index
    if old:
        # Legacy does not identify a primary venue through the consolidated row.
        return {}
    needed = ('Symbol','Msg Cat/Type','instrumentType','TransTime','SeqNum','partiId',
              'primaryListingMarketPartiId','lastClosePrice','totalVolume','prevClosePriceDate')
    s, k, cat, t, seq, participant, venue, px, vol, prev = (index[name] for name in needed)
    symbols = {symbol.encode() for symbol in symbols}
    prints = defaultdict(dict)
    for n, line in enumerate(source, 3):
        prefix = line.split(b',', s + 1)
        if len(prefix) <= s or (symbol := prefix[s].strip()) not in symbols:
            continue
        row = next(csv.reader([line.decode('ascii')]))
        if row[cat] != 'Equity':
            continue
        if row[k] in ('ConsolidatedEODSummary','ConsEOD'):
            ident = '@consolidated'
        elif row[k] in ('ParticipantEODSummary','PartEOD'):
            ident = row[participant]
        else:
            continue
        rank = (row[t], Decimal(row[seq].lstrip('_')), n)
        if ident not in prints[symbol] or prints[symbol][ident][0] < rank:
            prints[symbol][ident] = (rank, row[venue].strip(), row[px].strip(' _'),
                                     row[vol].strip(' _'), row[prev].strip(' _'))
    result = {}
    for symbol, latest in prints.items():
        if '@consolidated' not in latest:
            continue
        primary = latest['@consolidated'][1]
        if primary not in latest:
            continue
        _, _, price, volume, prior = latest[primary]
        if price and volume and Decimal(price) > 0 and Decimal(volume) > 0 and not prior:
            result[symbol.decode()] = (primary, Decimal(price))
    return result


def direct_price_cells(base, transfer, cta_dirs, calendar, rosters, pools):
    receipts = doc(base / 's01_48_source_admission/evidence.json')['receipts']
    routes = dated_routes(base, rosters, calendar)
    targets = defaultdict(set)
    for (signal, day), identities in routes.items():
        targets[day].update(value[0] for issue, value in identities.items() if issue in pools[signal])
    expected_names = {row['file']: day for day, row in receipts.items()}
    quotes, raw_mismatches = {}, []

    def accept(day, body, origin):
        if day in quotes:
            return
        expected = receipts[day]
        if len(body) != expected['bytes'] or sha256(body).hexdigest() != expected['sha256']:
            raw_mismatches.append((day, origin))
            return
        quotes[day] = direct_cta(body, targets[day], day)

    for folder in cta_dirs:
        for path in folder.glob('CTA.Summary.EODSUM.*'):
            day = expected_names.get(path.name.removesuffix('.gz'))
            if day is not None and day not in quotes:
                accept(day, gzip.decompress(path.read_bytes()) if path.suffix == '.gz' else path.read_bytes(), path.name)
    for name in CTA_ZIPS:
        path = transfer / name
        if not path.is_file():
            continue
        with ZipFile(path) as archive:
            for member in archive.namelist():
                leaf = Path(member).name
                day = expected_names.get(leaf.removesuffix('.gz'))
                if day is None or day in quotes:
                    continue
                body = archive.read(member)
                accept(day, gzip.decompress(body) if leaf.endswith('.gz') else body, name)
    assert not raw_mismatches, raw_mismatches[:3]
    cells = {}
    for (signal, day), identities in routes.items():
        if day not in quotes:
            continue
        for issue in pools[signal]:
            ticker, venue = identities.get(issue, ('', None))
            marked = quotes[day].get(ticker)
            if marked is not None and (venue is None or venue == marked[0]):
                cells[signal, issue, day] = marked
    return quotes, cells



def raw_crossstats(base, transfer, rows_by_source):
    found = defaultdict(list)
    for row in rows_by_source:
        found[row['session']].append(row)
    references = doc(base / 's01_nasdaq_cross_volume/sources.json')
    archive_path = transfer / 'VKR_S01_NASDAQ_CROSSSTATS_49_SOURCES_2026-11-29.zip'
    with ZipFile(archive_path) as archive:
        assert len(found) == len(references) == 49
        for record in references:
            raw = archive.read(record['file'])
            assert len(raw) == record['bytes'] and sha256(raw).hexdigest() == record['sha256']
            lines = raw.decode('ascii').splitlines()
            for row in found[record['date']]:
                day, ticker, exchange, _, size, *_ = [value.strip()
                    for value in lines[int(row['crossstats_line']) - 1].split(',')]
                assert day == date.fromisoformat(record['date']).strftime('%m/%d/%Y')
                assert (ticker, exchange, int(size)) == (
                    row['symbol'],row['crossstats_listing_market'],int(row['nasdaq_closing_cross_shares']))
    return len(references), sum(map(len,found.values()))


def source_checks(repo, transfer, cta_dirs):
    base = repo / 'research/completion'
    calendar = read_calendar(repo)
    rosters, pools = memberships(repo, calendar)
    keys = {(signal, issue) for signal, issues in pools.items() for issue in issues}
    cells = {(signal, issue, day) for signal, issue in keys for day in calendar[signal]}
    boundaries = {(signal, issue, day) for signal, issue in keys for day in (calendar[signal][0], calendar[signal][-1])}
    assert (len(keys), len(cells)) == (14609, 319880)
    assert len({day for _, _, day in boundaries}) == 49 and len({day for _, _, day in cells}) == 1004

    tape = unique(rows(base / 's01_48_source_admission/trade_issue_rows.csv'), 'signal', 'security_id', 'session')
    assert set(tape) <= boundaries and len(tape) == 750
    physical = defaultdict(set)
    for (signal, issue, day), row in tape.items():
        edge = -1 if row['side_of_interval'] == 'exit' else 0
        assert row['session'] == calendar[signal][edge]
        assert row['market_trade_ids'] and int(row['volume']) > 0 and Decimal(row['price_usd']) > 0
        assert row['latest_status_before_first_trade_et'] <= row['first_trade_time_et'] <= row['last_trade_time_et']
        physical[issue, day].add((row['market_trade_ids'], row['volume'], row['price_usd'],
                                  row['latest_status_before_first_trade_et']))
    assert len(physical) == 375 and all(len(witnesses) == 1 for witnesses in physical.values())
    sides = {(signal, day) for signal, _, day in tape}
    assert Counter(sum((signal, day) in sides for day in (days[0], days[-1]))
                   for signal, days in calendar.items()) == {0: 34, 1: 14}
    historic_counts = {row['signal']: int(row['full_daily_same_venue'])
                       for row in rows(base / 's01_48_source_admission/by_month.csv')}
    priced = unique(rows(base / 's01_primary_price_panel/pre_signal_priced_issues.csv'), 'signal', 'security_id')
    assert set(priced) <= keys and len(priced) == 5280
    assert all(len([key for key in priced if key[0] == signal]) == historic_counts[signal]
               for signal in list(calendar)[:24])
    assert sum(historic_counts.values()) == 10327

    crossstats_rows = rows(base / 's01_nasdaq_cross_volume/boundary_links.csv.gz')
    crossstats_sources, crossstats_raw_links = raw_crossstats(base, transfer, crossstats_rows)
    expected_crossstats = {(r['signal'], r['security_id'], r['session'])
                           for r in crossstats_rows
                           if r['pre_signal_scope'] == 'True' and int(r['nasdaq_closing_cross_shares'] or 0) > 0}
    assert expected_crossstats <= boundaries and len(expected_crossstats) == 9486

    base_cash = unique(rows(base / 's01_dividend_basis/cash_terms.csv.gz'), 'security_id','provider_ex_date')
    flagged = {(r['security_id'], r['ex_session']) for r in rows(base / 's01_48_source_admission/dividend_events.csv.gz')
               if 'dividends' in r['provider_event_types']}
    assert flagged == base_cash.keys() and len(flagged) == 4091
    extra_cash = unique(rows(base / 's01_dividend_basis/unflagged_cash_terms.csv'), 'security_id','bzx_ex_date')
    assert not flagged & extra_cash.keys() and len(extra_cash) == 2
    div = {(issue, ex): row['scheduled_pay_date'] for (issue, ex), row in (base_cash | extra_cash).items()}
    corp_by_issue = defaultdict(list)
    for (issue, ex), pay in div.items():
        corp_by_issue[issue].append((ex, pay))
    corp_links = {
        (signal, issue, ex, pay)
        for signal, issue in keys for ex, pay in corp_by_issue[issue]
        if calendar[signal][0] <= ex <= calendar[signal][-1] or ex < calendar[signal][0] <= pay
    }
    october = transfer / 'output/S01_B_2026-12-12_R2/events.csv'
    b = [row for row in rows(october) if row['scope'].startswith('313:')]
    for row in b:
        if 'возможная задержка' in row['scope']:
            corp_links.add((OCTOBER, row['security_id'], row['ex_date_provider'], row['payment_scheduled_date']))
    outgoing = {x for x in corp_links if x[3] > calendar[x[0]][-1]}
    incoming = {x for x in corp_links if x[2] < calendar[x[0]][0]}
    assert len(outgoing) == 2464 and len({x[0] for x in outgoing}) == 48
    assert len(incoming) == 2669 and len({x[0] for x in incoming}) == 47
    assert len(b) == len([x for x in corp_links if x[0] == OCTOBER]) == 108

    oct_folder = transfer / 'S01_A_2026-12-12_draft'
    oct_a = unique(rows(oct_folder / 'output/issue_sessions.csv'), 'security_id', 'session_date')
    assert set(oct_a) == {(issue, day) for signal, issue, day in boundaries if signal == OCTOBER}
    oct_keys = sorted(pools[OCTOBER])
    oct_identity = {f'I{i:03d}': issue for i, issue in enumerate(oct_keys, 1)}
    old_result = base / 's01_oct23_integration/result'
    old_oct = unique(rows(old_result / 'sessions.csv'), 'issue', 'session')
    assert {(oct_identity[short], day) for short, day in old_oct} == {
        (issue, day) for signal, issue, day in cells if signal == OCTOBER}
    receipt = doc(old_result / 'receipt.json')
    for name, fingerprint in receipt['output_sha256'].items():
        assert sha256((old_result / name).read_bytes()).hexdigest() == fingerprint
    assert len(oct_keys) == 313 and len(oct_a) == 626 and len(old_oct) == 7199

    cns = rows(base / 'm06_settlement_extension/cns_observations/daily.csv')
    calculations = rows(base / 'm06_settlement_extension/trade_dates.csv') + rows(
        base / 's01_dividend_basis/terminal_settlement_calendar.csv')
    trade_dates = [row['date'] for row in cns if row['xnys_trading_session'] == '1']
    settle_dates = [row['date'] for row in cns if row['candidate_standard_equity_settlement_day'] == '1']
    assert len(unique(calculations, 'trade_date')) == 1024
    for row in calculations:
        trade = row['trade_date']
        lag = 2 if trade < '2024-05-28' else 1
        settle = [day for day in settle_dates if day > trade][lag - 1]
        release = next(day for day in trade_dates if day > settle)
        assert settle == row['candidate_settlement_date'] and release == row['candidate_first_open_with_proceeds']
        if trade == TERMINAL:
            assert (settle, release) == ('2026-02-03', '2026-02-04')

    cta_dirs = (*cta_dirs, transfer / 'S01_A_2026-12-12_draft/inputs',
                transfer / '.research_work/s02_nov27_2026/cta_scale_controls')
    marks, raw_cells = direct_price_cells(base, transfer, cta_dirs, calendar, rosters, pools)
    for signal in (OCTOBER, LAST):
        if set(calendar[signal]) <= marks.keys():
            complete = {issue for issue in pools[signal] if all((signal, issue, day) in raw_cells for day in calendar[signal])}
            assert len(complete) == historic_counts[signal]
    print(json.dumps({'windows':len(calendar),'boundaries':49,'sessions':1004,'issue_keys':len(keys),'cells':len(cells),
                      'raw_cta_dates':len(marks),'raw_cta_cells':len(raw_cells),'market_links':len(tape),
                      'market_physical_keys':len(physical),'old_keyed_price_paths':len(priced),
                      'old_total_price_paths':sum(historic_counts.values()),'crossstats_links':len(expected_crossstats),
                      'crossstats_raw_files':crossstats_sources, 'crossstats_verified_rows':crossstats_raw_links,
                      'dividend_incoming':len(incoming),'dividend_after_exit':len(outgoing),
                      'october':[len(oct_keys),len(oct_a),len(old_oct),len(b)]}, ensure_ascii=False))
    return calendar, keys, cells, tape, expected_crossstats, corp_links, raw_cells, marks, old_oct, oct_identity, priced, rosters


def make_fiction():
    d0, d1, d2, d3, d4 = ('2024-05-31','2024-06-03','2024-06-04','2024-06-05','2024-06-06')
    account = 'independent-test-book'
    ids = [f'check-{i:03d}' for i in range(200)]
    first, last = ids[0], ids[-1]
    result = defaultdict(list)
    result['windows'].extend([{'signal':d0,'issues':ids,'sessions':[d1,d2]},
                              {'signal':d1,'issues':ids,'sessions':[d2,d3],'terminal':True}])
    for signal, sessions in [(d0,[d1,d2]),(d1,[d2,d3])]:
        result['books'].append(dict(signal=signal,account=account,opening_ref='initial book',
                                    closing_ref='reconciled book',pending_ref='order log',
                                    reconciliation_ref='matched ledger',active_positions_ref='positions',active_issues=ids))
        for issue in ids:
            result['coverage'].append(dict(signal=signal,issue=issue,account=account,complete_ref='event tape'))
            for day in sessions:
                result['prices'].append(dict(signal=signal,issue=issue,session=day,price='cta_primary_raw',
                                             identity='dated',source='fictitious exchange'))
                if day != d3:
                    result['markets'].append(dict(signal=signal,issue=issue,session=day,listing='dated',
                                                  print_ref=f'print-{day}-{issue}',trade_status='not_halted',
                                                  correction_chain='confirmed',source='fictitious exchange print'))
    for issue in ids:
        for day in (d1,d2):
            order_id = f'{issue}/{day}'
            result['order_plans'].append(dict(account=account,issue=issue,session=day,kind='registered',
                                             coverage_ref='fictitious order plans',order_ids=[order_id]))
            settled, available = (d2,d3) if day == d1 else (d3,d4)
            result['orders'].append(dict(account=account,issue=issue,session=day,order_id=order_id,
                registration_ref='broker accept',admissibility='approved',admissibility_ref='rules passed',
                outcome='filled',outcome_ref='matched fill',lots=3,filled_lots=3,side='sell',
                settled_at=f'{settled}T08:30:00-04:00',settlement_ref='settlement',
                available_at=f'{available}T09:30:00-04:00',availability_ref='spend rule'))
    result['settlements'].extend([dict(session=d1,settlement=d2,first_open=d3),dict(session=d2,settlement=d3,first_open=d4)])
    result['events'].append(dict(event_id='synthetic-reorganization',issue=last,effective=d1,
                                 scheduled_pay=d2,kind='spin_off',needs_stock=True,needs_cash=True))
    result['links'].append(dict(signal=d0,issue=last,event_ids=['synthetic-reorganization']))
    result['actions'].append(dict(account=account,event_id='synthetic-reorganization',right='entitled',right_ref='on register',
                                  delivered_at=f'{d1}T08:30:00-04:00',stock_delivery_ref='stock credit',
                                  posted_at=f'{d1}T08:30:00-04:00',posting_ref='cash credit',
                                  available_at=f'{d2}T10:30:00-04:00',availability_ref='usable balance'))
    return result, first, last, d0, d1, d2, d3


def synthetic():
    from research.completion.s48_admission.engine import Evidence, summarize_window

    records, first, last, signal, entry, shared, terminal = make_fiction()

    def repeat(payload, index=0):
        with TemporaryDirectory() as name:
            path = Path(name) / 'independent.json'
            path.write_text(json.dumps(payload))
            windows, evidence = Evidence.from_json(path)
        findings, counts = summarize_window(windows[index], evidence, width=200)
        return findings, counts, evidence

    def change(array, predicate, name, value=None, *, remove=True):
        payload = deepcopy(records)
        target, = (row for row in payload[array] if predicate(row))
        if remove:
            target.pop(name)
        else:
            target[name] = value
        return payload

    paths, coverage, evidence = repeat(records)
    assert coverage['strict_paths'] == 200 and coverage['admitted']
    remove_status = change('markets', lambda r: r['issue'] == last and r['session'] == shared and r['signal'] == signal,
                           'trade_status')
    bad_paths, bad, _ = repeat(remove_status)
    assert bad['strict_paths'] == 199 and not bad['admitted']
    assert bad_paths[last][1] == [(shared,'trade_status_unverified','')]
    assert repeat(records)[1]['strict_paths'] == 200

    tests = [
        ('order_outcome_unverified',change('orders',lambda r:r['issue']==last and r['session']==entry,'outcome_ref')),
        ('cash_posting_unverified', change('actions',lambda r:True,'posting_ref')),
        ('stock_delivery_unverified', change('actions',lambda r:True,'stock_delivery_ref')),
        ('cash_availability_unverified', change('actions',lambda r:True,'available_at')),
        ('cash_posting_unverified', change('actions',lambda r:True,'posted_at','unknown',remove=False)),
        ('right_unverified', change('actions',lambda r:True,'account','different-owner',remove=False)),
        ('trade_settlement_unverified', change('orders',lambda r:r['issue']==last and r['session']==entry,
                                               'settled_at','2023-01-03T08:00:00-05:00',remove=False)),
    ]
    crossstats = change('markets',lambda r:r['issue']==last and r['session']==entry and r['signal']==signal,'print_ref')
    target, = (r for r in crossstats['markets'] if r['issue']==last and r['session']==entry and r['signal']==signal)
    target['crossstats'] = True
    tests.append(('market_print_unverified',crossstats))
    mislabeled = deepcopy(crossstats)
    wrong = next(r for r in mislabeled['markets']
                 if r['signal']==signal and r['issue']==last and r['session']==entry)
    wrong.update(print_ref='258256',source='nasdaq_cross_volume:raw')
    tests.append(('market_print_unverified',mislabeled))
    for reason, malformed in tests:
        outcome, table, _ = repeat(malformed)
        assert table['strict_paths'] == 199 and not table['admitted'], reason
        assert reason in {cause for _,cause,_ in outcome[last][1]}, reason

    terminal_paths, terminal_counts, ledger = repeat(records,index=1)
    assert terminal_counts['strict_paths']==200 and not terminal_counts['admitted']
    assert terminal_counts['account_complete'] and terminal_counts['verdict']=='diagnostic_terminal_ready'
    assert all(path[-1]['order_outcome']=='not_scheduled' for path,_ in terminal_paths.values())
    identity = records['books'][0]['account']
    shared_key = (identity,f'{first}/{shared}')
    assert shared_key in ledger.orders
    assert len(ledger.orders)==400 and coverage['registered_orders']==400 and terminal_counts['registered_orders']==200

    orphan = deepcopy(records)
    orphan['orders'].append(dict(account=identity,issue=first,session=terminal,order_id='orphan',outcome='unknown',
                                 registration_ref='already scheduled',deferred_ref='broker carry',origin_session=shared))
    try:
        diagnostic, summary, _ = repeat(orphan,index=1)
    except ValueError:
        pass
    else:
        assert not summary['account_complete'] and summary['verdict']!='diagnostic_terminal_ready', diagnostic[first]
    after_close = deepcopy(records)
    proof, = after_close['actions']
    proof.update(posted_at=f'{shared}T18:00:00-04:00',available_at=f'{shared}T19:00:00-04:00')
    after_close_items, after_close_summary, _ = repeat(after_close)
    assert after_close_summary['strict_paths']==199 and 'cash_posting_unverified' in {
        reason for _, reason, _ in after_close_items[last][1]}

    delayed = deepcopy(records)
    sale = next(row for row in delayed['orders'] if row['issue']==last and row['session']==entry)
    sale.update(settled_at='2024-06-07T08:30:00-04:00',available_at='2024-06-08T10:00:00-04:00')
    delayed_items, delayed_summary, _ = repeat(delayed)
    assert delayed_summary['strict_paths']==199 and 'sale_cash_availability_unverified' in {
        reason for _, reason, _ in delayed_items[last][1]}
    sale['available_at'] = '2024-06-10T09:30:00-04:00'
    assert repeat(delayed)[1]['strict_paths']==200

    contingent = deepcopy(records)
    contingent['events'].append(dict(event_id='synthetic-residual-right',issue=last,effective=entry,
                                     scheduled_pay='',kind='contingent_merger_right',needs_stock=False,needs_cash=True,contingent_payout=True))
    contingent['links'][0]['event_ids'].append('synthetic-residual-right')
    contingent['actions'].append(dict(account=identity,event_id='synthetic-residual-right',
                                      right='entitled',right_ref='registered CVR'))
    contingent_items, contingent_summary, _ = repeat(contingent)
    assert contingent_summary['strict_paths']==199 and 'contingent_disposition_unverified' in {
        reason for _, reason, _ in contingent_items[last][1]}
    contingent['actions'][-1].update(terminated_without_payment_ref='custody release attestation',
                                    terminated_at=f'{shared}T13:00:00-04:00')
    assert repeat(contingent)[1]['strict_paths']==200
    rejected = deepcopy(records)
    sale = next(row for row in rejected['orders'] if row['issue']==last and row['session']==entry)
    sale.update(outcome='rejected',filled_lots=0)
    reject_paths, reject_table, _ = repeat(rejected)
    assert reject_table['strict_paths']==200 and reject_paths[last][0][0]['order_outcome']=='rejected'
    assert reject_paths[last][0][0]['sale_cash_availability']=='not_applicable'
    sale.update(outcome='partial',filled_lots=1,remainder_resolution_ref='cancel unfilled balance')
    partial_paths, partial_table, _ = repeat(rejected)
    assert partial_table['strict_paths']==200 and partial_paths[last][0][0]['order_outcome']=='partial'
    sale.pop('remainder_resolution_ref')
    open_paths, open_table, _ = repeat(rejected)
    assert open_table['strict_paths']==199 and 'order_remainder_unverified' in {r for _,r,_ in open_paths[last][1]}

    empty = deepcopy(records)
    plan = next(row for row in empty['order_plans'] if row['issue']==last and row['session']==entry)
    order_id, = plan['order_ids']
    plan.update(kind='none',order_ids=[])
    empty['orders']=[row for row in empty['orders'] if row['order_id']!=order_id]
    empty_paths, empty_table, _ = repeat(empty)
    assert empty_table['strict_paths']==200 and empty_paths[last][0][0]['order_outcome']=='not_scheduled'

    carried = deepcopy(records)
    carried['events'][0]['scheduled_pay']='2024-06-06'
    holder, = carried['actions']
    for name in ('posted_at','posting_ref','available_at','availability_ref'):
        holder.pop(name)
    holder.update(cash_claim_ref='amount and schedule on closing ledger',followup_ref='claim in journal beyond exit')
    assert repeat(carried)[1]['strict_paths']==200
    holder.pop('cash_claim_ref')
    unresolved, unresolved_table, _ = repeat(carried)
    assert unresolved_table['strict_paths']==199 and 'cash_posting_unverified' in {
        reason for _, reason, _ in unresolved[last][1]}

    print('Независимая синтетика 200 → 199 → 200 и подмены прошли. Проверены отказы, частичное исполнение, '
          'общая граница, открытые права и терминал')


def permanent_keys(base, transfer, pool_keys, rosters):
    identifiers = {issue for _, issue in pool_keys}
    for path in ('s01_dividend_basis/cash_terms.csv.gz', 's01_dividend_basis/unflagged_cash_terms.csv',
                 's01_48_source_admission/verified_split_flags.csv',
                 's01_nyse_exdate/issuer_terms_by_signal.csv',
                 's01_48_source_admission/dividend_events.csv.gz'):
        identifiers.update(row['security_id'] for row in rows(base / path))
    for row in rows(base / 's01_48_source_admission/spin_off_flags.csv'):
        identifiers.update('CUSIP.' + row[key] for key in ('parent_cusip', 'distributed_cusip') if row[key])
    for issue, row in doc(base / 's01_48_source_admission/retired_issue_evidence.json')['issues'].items():
        identifiers.update((issue, row['successor_security_id']))
    for row in doc(base / 's01_monthly_paths/corporate_events.json'):
        identifiers.update(row[key] for key in ('security_id', 'successor_security_id') if row[key])
    ca_tickers = {'PBCT','MTB','DRE','PLD','FRC','FRCB','WBA','XLNX','AMD','CERN','CTXS','ABMD','MRO','COP','CTLT'}
    identifiers.update(i for issues in rosters.values() for i, ticker in issues.items() if ticker in ca_tickers)
    for row in rows(transfer / 'output/S01_B_2026-12-12_R2/events.csv'):
        if row['ticker'] in {'ATVI','MMP','DHR'}:
            identifiers.add(row['security_id'])
    controls = transfer / 'output/S01_B_2026-12-12_R2/contingent_transitions.csv'
    identifiers.update(row['predecessor'] for row in rows(controls))
    return sorted(identifiers)


def compare_output(repo, transfer, result):
    (calendar, keys, cells, tape, crossstats, div_links, raw, raw_marks,
     old_oct, oct_identity, priced, rosters) = result
    base = repo / 'research/completion'
    root = base / 's48_admission/result'
    receipt = doc(root / 'receipt.json')
    assert receipt['base_revision']==BASE
    for name, fingerprint in receipt['output_sha256'].items():
        assert sha256((root / name).read_bytes()).hexdigest() == fingerprint, name
    stable = permanent_keys(base, transfer, keys, rosters)
    assert sha256(''.join(f'{key}\n' for key in stable).encode()).hexdigest() == receipt['security_key_order_sha256']
    ids = {f'U{i:04d}': issue for i, issue in enumerate(stable, 1)}
    labels = {value: key for key, value in ids.items()}
    new_paths = unique(rows(root / 'issues.csv.gz'), 'signal', 'issue')
    new_cells = unique(rows(root / 'sessions.csv.gz'), 'signal', 'issue', 'session')
    assert {(signal, ids[issue]) for signal, issue in new_paths} == keys
    assert {(signal, ids[issue], day) for signal, issue, day in new_cells} == cells
    direct = {(signal, ids[issue], day) for (signal, issue, day), row in new_cells.items()
              if row['daily_price'] == 'cta_primary_raw'}
    assert direct == raw.keys(), { 'missing': sorted(raw.keys()-direct)[:3], 'extra': sorted(direct-raw.keys())[:3] }
    assert set(receipt['market_inputs']['cta_direct_by_date']) == raw_marks.keys()
    witnessed = {(signal, ids[issue], day) for (signal, issue, day), row in new_cells.items()
                 if row['market_print'] == 'observed' and row['trade_status'] == 'not_halted'}
    volume_only = {(signal, ids[issue], day) for (signal, issue, day), row in new_cells.items() if row['crossstats']=='True'}
    assert witnessed == tape.keys()
    assert volume_only == crossstats
    assert all(row['order_outcome']=='unknown' for row in new_cells.values() if row['phase'] in {'entry','exit'})

    for (short, day), old in old_oct.items():
        current = new_cells[OCTOBER, labels[oct_identity[short]], day]
        old_price = old['daily_price']
        assert current['daily_price'] == ('cta_primary_raw' if old_price=='primary_cta' else 'october_diagnostic')
        day_is_trade = old['market_print']=='observed' and old['trade_status']=='not_halted_before_print'
        assert (current['market_print']=='observed' and current['trade_status']=='not_halted') == day_is_trade

    by_window = unique(rows(root / 'by_window.csv'), 'signal')
    assert set(by_window) == {(signal,) for signal in calendar}
    primary = {'cta_primary_raw','cta_primary_cell_receipt','cta_primary_path_receipt','nocp_primary_dated'}
    for signal, days in calendar.items():
        reported = by_window[signal,]
        keyed_width = sum(all(new_cells[signal, labels[issue], day]['daily_price'] in primary
                              for day in days) for day_signal, issue in keys if day_signal==signal)
        assert int(reported['keyed_primary_price_paths'])==keyed_width
        entry_count = sum((signal, issue, days[0]) in tape for s, issue in keys if s==signal)
        exit_count = sum((signal, issue, days[-1]) in tape for s, issue in keys if s==signal)
        assert [int(reported[k]) for k in ('entry_print_status','exit_print_status','strict_paths',
                                         'registered_orders','published_strict_paths')] == [entry_count,exit_count,0,0,0]
        assert reported['account_complete']==reported['interval_admitted']=='False'
    assert receipt['terminal']['calendar_exit_order']=='not_scheduled'
    assert receipt['terminal']['forced_liquidation'] is False
    assert receipt['keyed_primary_price_paths']==5480
    assert all(row['calendar_order']=='not_scheduled'
               for (signal, _, day), row in new_cells.items() if signal==LAST and day==TERMINAL)
    assert receipt['terminal']['data_verdict']=='diagnostic_terminal_blocked'
    assert all(row['order_outcome'] in {'unknown','unverified'}
               for (signal, _, day), row in new_cells.items() if signal==LAST and day==TERMINAL)

    events = unique(rows(root / 'events.csv.gz'), 'event')
    links = unique(rows(root / 'event_links.csv.gz'), 'signal','issue','event')
    actual_div_links = {
        (signal, ids[issue], events[event,]['effective'], events[event,]['scheduled_pay'])
        for signal, issue, event in links if events[event,]['kind']=='dividend'
    }
    assert actual_div_links == div_links
    in_account = [events[event,] for signal, issue, event in links if signal==OCTOBER and not issue]
    assert len([event for event in in_account if 'contingent_transitions.csv' in event['source']])==4

    price_types = {'cta_primary_raw','cta_primary_cell_receipt','cta_primary_path_receipt','nocp_primary_dated'}
    account_reasons = {'opening_book_unverified','closing_book_unverified',
                       'pending_orders_unverified','book_reconciliation_unverified'}
    collected = {key: account_reasons | {'action_coverage_unverified'} for key in new_paths}
    expected_gap = {}
    for key, row in new_cells.items():
        expected = set()
        if row['daily_price'] not in price_types:
            expected.add('primary_daily_price_unverified')
        if row['identity']!='dated':
            expected.add('dated_issue_identity_unverified')
        if row['phase'] in ('entry','exit'):
            if row['listing']!='dated':
                expected.add('primary_listing_unverified')
            if row['market_print']!='observed':
                expected.add('market_print_unverified')
            if row['trade_status']!='not_halted':
                expected.add('trade_status_unverified')
            if row['corrections']!='confirmed':
                expected.add('correction_chain_unverified')
            expected.update(('order_plan_unverified','order_outcome_unverified'))
        assert set(filter(None,row['reasons'].split('|'))) == expected, key
        collected[key[:2]].update(expected)
        for reason in expected:
            expected_gap.setdefault((key[2],key[1],'','',reason),set()).add(key[0])
    for (signal, issue, event), row in links.items():
        record = events[event,]
        expected = {'right_unverified'}
        if record['kind'] in {'unresolved_action_flag','flag_after_retirement'}:
            expected.add('corporate_action_type_unverified')
        if record['kind'] == 'contingent_merger_right' or record.get('contingent_payout') == 'True':
            expected.add('contingent_disposition_unverified')
        if record['needs_stock']=='True':
            expected.add('stock_delivery_unverified')
        if record['needs_cash']=='True':
            expected.update(('cash_posting_unverified','cash_availability_unverified'))
        assert set(row['reasons'].split('|'))==expected, (signal, issue, event)
        if issue:
            collected[(signal,issue)].update(expected)
        for reason in expected:
            expected_gap.setdefault((record['effective'], issue, '' if issue else row['account_scope'],event,reason),
                                    set()).add(signal)
    for (signal, issue), row in new_paths.items():
        assert row['strict']=='False' and set(row['reasons'].split('|'))==collected[signal,issue], (signal,issue)
        scope = row['account_scope']
        for reason in account_reasons:
            expected_gap.setdefault((signal,'',scope,'',reason),set()).add(signal)
        reason = 'action_coverage_unverified'
        expected_gap.setdefault((signal,issue,'','',reason),set()).add(signal)

    received_gap = defaultdict(set)
    totals = Counter()
    seen_groups = defaultdict(set)
    for row in rows(root / 'gap_keys.csv.gz'):
        affected = set(row['signals'].split('|'))
        assert len(affected) == int(row['intervals_affected'])
        reason = row['reason']
        groups = tuple(row[name] for name in ('date','issue','account_scope','event','reason'))
        received_gap[groups] |= affected
        totals[reason] += 1
        seen_groups[reason] |= affected
    assert received_gap==expected_gap, (list(received_gap.keys()-expected_gap.keys())[:3],
                                        list(expected_gap.keys()-received_gap.keys())[:3])
    for row in rows(root / 'gap_groups.csv'):
        reason = row['reason']
        assert (int(row['keys']), int(row['intervals_affected'])) == (totals[reason],len(seen_groups[reason]))
        assert all(row[k] for k in ('required_field','cause','record_to_clear','checked_source'))
    print(json.dumps({'actual_issue_keys':len(new_paths),'actual_cells':len(new_cells),
        'confirmed_tape_keys':len(witnessed),'exact_gap_keys_without_source':len(received_gap),
        'linked_dividends':len(actual_div_links),'event_links':len(links),'events':len(events)},ensure_ascii=False))


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--repo', type=Path, default=Path.cwd())
    parser.add_argument('--transfer', type=Path, required=True)
    parser.add_argument('--cta-dir', type=Path, action='append', default=[])
    parser.add_argument('--compare', action='store_true')
    parser.add_argument('--synthetic', action='store_true')
    parser.add_argument('--only-synthetic', action='store_true')
    args = parser.parse_args()
    sys.path.insert(0,str(args.repo.resolve()))
    if args.synthetic or args.only_synthetic:
        synthetic()
    if not args.only_synthetic:
        repeated = source_checks(args.repo,args.transfer,args.cta_dir)
        if args.compare:
            compare_output(args.repo, args.transfer, repeated)
