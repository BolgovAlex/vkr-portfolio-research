"""Check early SEC identity and fund marks against two frozen daily archives."""

from collections import Counter, defaultdict
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import tarfile
from urllib.request import Request, urlopen

import numpy as np
import pandas as pd

from s02_early_coverage_round2 import (ROOT, BASE, FOLLOW, PROSPECTUSES, calendar_before_signals,
                                      digest, frozen, read_json, read_reports, reconcile_anchor,
                                      verified_valuations)
from replay import clock, issue_key
from parse_filings import cusip_valid


OUT = ROOT / 'research/stages/s02/early_coverage_round3'
RAW = ROOT / '.research_work/long_history/s02_early_coverage_round3/raw'
INDICES = ROOT / '.research_work/long_history/s02_secondpass/raw'
ROUND2 = ROOT / 'research/stages/s02/early_coverage_round2'
CMU = 'https://db.cs.cmu.edu/files/data/stocks/'
CMU_SIZE = 174086097
CMU_SHA = '0c57ced65ffc0b2f79e2d0962f09581377d3e442bbafd9fca60b6cd06cf01813'
HOLDERS = {'102909': 'vanguard', '93751': 'state_street', '915422': 'barclays'}
FUNDS = {'36405': 'vanguard_fund', '857114': 'dreyfus'}
NUMBER = r'[0-9][0-9,]*'
CUSIP = r'[0-9A-Z*@#]'
ISSUE = r'COM(?: NEW)?|COMMON(?: STOCK)?|(?:COM |ORD )?CL [A-Z](?: NEW)?|ORD(?:INARY)?(?: SHS)?'
VANG = re.compile(rf'^\s*(\S.*?)\s{{2,}}({ISSUE})\s+({CUSIP}{{9}})\s+({NUMBER})\s+({NUMBER})\s*SH\b', re.I)
STATE = re.compile(rf'^\s*(\S.*?)\s{{2,}}({ISSUE})\s+({CUSIP}{{7,8}})\s+({NUMBER})\s+({NUMBER})(?:\s|$)', re.I)
DREYFUS = re.compile(rf'^\s*(\S.*?)\s{{2,}}({NUMBER})(?:\s+\(?[a-z]\)?)?\s{{2,}}\$?\s*({NUMBER})\s*$', re.I)
VANG_FUND = re.compile(rf'^\s*(\S.*?)\s{{2,}}({NUMBER})\s+\$?\s*({NUMBER})\s*$')
KEYS = ['signal_date', 'security_id']


def integer(value):
    return int(value.replace(',', ''))


def download(url, path):
    if not path.exists():
        request = Request(url, headers={'User-Agent': 'Academic data reproduction research@openai.com'})
        with urlopen(request, timeout=35) as response:
            path.write_bytes(response.read())
    return path


def cmu_archive():
    path = RAW / 'cmu_history.tar.gz'
    if not path.exists():
        partial = path.with_suffix('.part')
        with partial.open('wb') as output:
            block = 4 * 1024 * 1024
            for begin in range(0, CMU_SIZE, block):
                end = min(begin + block, CMU_SIZE) - 1
                for attempt in range(3):
                    request = Request(CMU + f'history.tar.gz?range={begin}-{attempt}',
                                      headers={'Range': f'bytes={begin}-{end}'})
                    try:
                        with urlopen(request, timeout=35) as response:
                            data = response.read()
                            assert response.headers['Content-Range'] == f'bytes {begin}-{end}/{CMU_SIZE}'
                            assert len(data) == end - begin + 1
                        break
                    except (OSError, AssertionError):
                        if attempt == 2:
                            raise
                output.write(data)
        assert digest(partial) == CMU_SHA
        partial.replace(path)
    assert digest(path) == CMU_SHA
    return path


def read_cmu(calendar):
    catalog = download(CMU + 'history.txt', RAW / 'cmu_history.txt')
    names = dict(line.split(', ', 1) for line in catalog.read_text(encoding='utf-8').splitlines()
                 if not line.startswith('#'))
    low, high = (str(date.date()).encode() for date in calendar.index[[0, -1]])
    valid_days = {str(date.date()).encode() for date in calendar.index}
    rows, stats = [], Counter()
    path = cmu_archive()
    cached = RAW / f'cmu_{low.decode()}_{high.decode()}_{CMU_SHA[:10]}.parquet'
    cached_stats = cached.with_suffix('.json')
    if cached.exists() and cached_stats.exists():
        subset = pd.read_parquet(cached)
        manifest = read_json(cached_stats)
        assert manifest['sha256'] == digest(cached)
        return (subset.pivot(index='date', columns='ticker', values='close').reindex(calendar.index),
                names, manifest['stats'], [path, catalog])
    with tarfile.open(path, mode='r|gz') as archive:
        for member in archive:
            if not member.isfile() or not member.name.endswith('.csv'):
                continue
            ticker = Path(member.name).stem
            stats['archive_csv_files'] += 1
            for line in archive.extractfile(member):
                if line.startswith(b'#') or not line.strip():
                    continue
                fields = line.strip().replace(b'\t', b',').split(b',')
                if not low <= fields[0] <= high:
                    continue
                stats['window_rows'] += 1
                if len(fields) != 6:
                    stats['malformed_rows'] += 1
                    continue
                if fields[0] not in valid_days:
                    stats['off_calendar_rows'] += 1
                    continue
                try:
                    close, volume, opening, low_price, high_price = map(float, fields[1:])
                except ValueError:
                    stats['unparsed_rows'] += 1
                    continue
                if close <= 0 or volume <= 0 or not np.isfinite([close, volume]).all():
                    stats['nonpositive_close_or_volume'] += 1
                    continue
                if low_price > 0 and high_price > 0 and not low_price <= close <= high_price:
                    stats['ohlc_violations'] += 1
                    continue
                rows.append((fields[0], ticker, close, volume))
    subset = pd.DataFrame(rows, columns=['date', 'ticker', 'close', 'volume'])
    subset['date'] = pd.to_datetime(subset.date.str.decode('ascii'))
    duplicated = subset.duplicated(['date', 'ticker'], keep=False)
    stats['duplicate_rows_excluded'] = int(duplicated.sum())
    subset = subset.loc[~duplicated].sort_values(['date', 'ticker'])
    stats.update(usable_rows=len(subset), catalog_symbols=len(names), used_symbols=subset.ticker.nunique())
    subset.to_parquet(cached, index=False)
    cached_stats.write_text(json.dumps({'sha256': digest(cached), 'stats': dict(stats)}), encoding='utf-8')
    return subset.pivot(index='date', columns='ticker', values='close').reindex(calendar.index), names, stats, [path, catalog]


def official_rows():
    for index in sorted(INDICES.glob('*master.idx')):
        if index.name[:4] not in {'1999', '2000', '2001', '2002'}:
            continue
        with index.open(encoding='latin1') as stream:
            for line in stream:
                if not line.startswith(tuple(f'{cik}|' for cik in HOLDERS | FUNDS)):
                    continue
                cik, name, form, filed, path = line.rstrip().split('|')
                if (cik in HOLDERS and form not in {'13F-HR', '13F-HR/A'}) or (cik in FUNDS and form != 'N-30D'):
                    continue
                if filed > '2002-04-30':
                    continue
                yield {'cik': cik, 'registrant': name, 'form': form, 'filing_date': filed,
                       'accession': Path(path).stem, 'url': 'https://www.sec.gov/Archives/' + path,
                       'edgar_index': index.relative_to(ROOT).as_posix()}


def full_cusip(prefix):
    prefix = prefix.zfill(8)
    return next((prefix + n for n in '0123456789' if cusip_valid(prefix + n)), None)


def class_name(name, issue):
    base = issue_key(name)
    match = re.search(r'CL ([A-Z])', issue.upper())
    if match and not re.search(r'\bCLASS [A-Z]\b', base):
        return f'{base} CLASS {match[1]}'
    return base


def parse_holder(lines, record, source):
    marks = []
    pattern = VANG if source == 'vanguard' else STATE
    for index, line in enumerate(lines, start=1):
        match = pattern.match(line)
        if not match:
            continue
        name, issue, cusip, value, shares = match.groups()
        cusip = full_cusip(cusip) if source == 'state_street' else cusip.upper()
        if not cusip or not cusip_valid(cusip):
            continue
        value, shares = integer(value), integer(shares)
        if not shares or not value:
            continue
        marks.append((index, name, class_name(name, issue), cusip, value, shares))
    frame = pd.DataFrame(marks, columns=['line_no', 'issuer_name', 'issuer_key', 'cusip', 'value', 'shares'])
    frame['price_usd'] = (1000 if source == 'vanguard' else 1) * frame.value / frame.shares
    return frame


def parse_fund(lines, source):
    starts = [i for i, line in enumerate(lines) if re.match(r'^\s*COMMON STOCKS\s*(?:\(|--)(?:\d|\.)', line, re.I)]
    proofs = []
    for start in starts:
        stop = next((i for i in range(start + 1, len(lines)) if lines[i].strip().upper() == 'TOTAL COMMON STOCKS'), None)
        if stop is None:
            continue
        total = next((re.search(r'\bCOST[^)]*\).*?\$?\s*([\d,]+)\s*$', text, re.I)
                      for text in lines[stop + 1:stop + 6]
                      if re.search(r'\bCOST[^)]*\).*?\$?\s*([\d,]+)\s*$', text, re.I)), None)
        if total is None:
            continue
        expected = integer(total[1])
        rows = []
        for i in range(start + 1, stop):
            text = re.sub(r'^\s*(?:-\s*-|\*)?\s*', '', lines[i]).rstrip()
            match = (VANG_FUND if source == 'vanguard_fund' else DREYFUS).fullmatch(text)
            if match:
                name, shares, mark = match.groups()
                if not re.search(r'[A-Za-z]', name):
                    continue
                if source == 'vanguard_fund' and lines[i].startswith(('   ', '    ')) and not lines[i].startswith('     '):
                    previous = lines[i - 1].strip().removeprefix('- - ').lstrip('* ')
                    if previous and not re.search(r'\d\s*$', previous) and re.search(r'[A-Za-z]', previous):
                        name = previous + ' ' + name
                rows.append((i + 1, name, issue_key(name), integer(shares), integer(mark)))
        if 480 <= len(rows) <= 540:
            proofs.append((start + 1, len(rows), expected, sum(row[-1] for row in rows)))
            if expected == sum(row[-1] for row in rows):
                frame = pd.DataFrame(rows, columns=['line_no', 'issuer_name', 'issuer_key', 'shares', 'value'])
                frame['value_usd'] = frame.value * (1000 if source == 'vanguard_fund' else 1)
                frame['price_usd'] = frame.value_usd / frame.shares
                return frame, proofs
    return pd.DataFrame(), proofs


def separate_13f_date_check(vintage, prices, aliases, calendar, tolerance):
    comparisons = []
    per_report = vintage.groupby(['source', 'accession', 'report_date', 'available_at_utc'], sort=True)
    for (source, accession, report_date, cutoff), report in per_report:
        position = calendar.index.get_indexer([report_date], method='pad')[0]
        if position < 1:
            continue
        target, previous = calendar.index[position], calendar.index[position - 1]
        sample = at_signal(aliases, cutoff)
        sample = sample.loc[sample.report_date.le(report_date) & sample.report_date.ge(report_date - pd.Timedelta(days=120))]
        symbol_groups = sample.groupby('issuer_key').ticker_key.agg(lambda values: tuple(sorted(set(values))))
        name_groups = report.groupby('issuer_key').cusip.nunique()
        for name, rows in report.groupby('issuer_key'):
            candidates = symbol_groups.get(name, ())
            if name_groups[name] != 1 or len(candidates) != 1 or len(rows) != 1:
                continue
            symbol = candidates[0]
            if symbol not in prices.columns:
                continue
            published = float(rows.price_usd.iat[0])
            observed = prices.loc[[target, previous], symbol].to_numpy()
            if not np.isfinite(observed).all() or published <= 0:
                continue
            errors = np.abs(observed / published - 1)
            matches = errors <= tolerance
            outcome = ('both' if matches.all() else 'report_close' if matches[0] else
                       'previous_close' if matches[1] else 'neither')
            comparisons.append({'source': source, 'accession': accession, 'report_date': report_date,
                                'close_date': target, 'preceding_close_date': previous, 'ticker': symbol,
                                'cusip': rows.cusip.iat[0], 'price_13f': published, 'cmu_close': observed[0],
                                'cmu_previous_close': observed[1], 'relative_error': errors[0],
                                'previous_relative_error': errors[1], 'matches': outcome})
    return pd.DataFrame(comparisons)


def read_sec():
    holder, fund, records = [], [], []
    for item in official_rows():
        source = (HOLDERS | FUNDS)[item['cik']]
        path = download(item['url'], RAW / f"{item['accession']}.txt")
        document = path.read_text(encoding='latin1')
        reported = pd.Timestamp(re.search(r'^CONFORMED PERIOD OF REPORT:\s*(\d{8})', document, re.M)[1])
        timestamp = clock(item, document)
        lines = document.splitlines()
        cover_date = re.search(r'Report for (?:the )?Calendar Year or Quarter Ended:\s*([A-Za-z]+\s+\d{1,2},\s*\d{4})',
                               document, re.I)
        cover_reported = pd.Timestamp(cover_date[1]) if cover_date else None
        amendment = bool(re.search(r'\[\s*X\s*\]\s*adds new holdings entries', document, re.I))
        if source in HOLDERS.values():
            if cover_reported is not None:
                reported = cover_reported
            assert reported.is_quarter_end and reported <= pd.Timestamp(item['filing_date'])
            frame, proofs = parse_holder(lines, item, source), []
            if len(frame) < 100:
                frame = frame.iloc[:0]
            destination = holder
        else:
            frame, proofs = parse_fund(lines, source)
            destination = fund
        records.append(item | {'sha256': digest(path), 'file': path.relative_to(ROOT).as_posix(), 'source': source,
                               'available_at_utc': timestamp.isoformat(), 'report_date': str(reported.date()),
                               'adds_holdings': amendment, 'parsed_usable_rows': len(frame), 'fund_reconciliation': proofs})
        if not frame.empty:
            destination.append(frame.assign(source=source, accession=item['accession'], report_date=reported,
                                            available_at_utc=timestamp, adds_holdings=amendment))
    return pd.concat(holder, ignore_index=True), pd.concat(fund, ignore_index=True), records


def at_signal(frame, cutoff):
    return frame.loc[frame.available_at_utc.le(cutoff)]


def without_revisions(holders):
    fields = ['source', 'report_date', 'available_at_utc', 'accession']
    records = holders.loc[~holders.adds_holdings, fields].drop_duplicates()
    records = records.sort_values(['source', 'report_date', 'available_at_utc', 'accession'])
    surviving = records.drop_duplicates(['source', 'report_date'], keep='last')
    supplements = holders.loc[holders.adds_holdings, fields].drop_duplicates().merge(
        surviving, on=['source', 'report_date'], suffixes=('', '_base'), validate='many_to_one')
    supplements = supplements.loc[supplements.available_at_utc.ge(supplements.available_at_utc_base)]
    return holders.loc[holders.accession.isin(set(surviving.accession) | set(supplements.accession))]


def fund_anchors(rows, dates, first, tolerance, minimum=2):
    data = []
    for date in sorted({dates.asof(row.report_date) for row in rows}, reverse=True):
        if pd.isna(date):
            continue
        listed = [row for row in rows if dates.asof(row.report_date) == date]
        values = [row.price_usd for row in listed]
        if max(values) / min(values) - 1 > tolerance:
            return None, 'conflicting_fund_marks'
        data.append((date, float(np.median(values)), '+'.join(sorted({row.accession for row in listed}))))
        if len(data) >= minimum and date <= first:
            return data, None
    return None, 'missing_early_fund_marks'


def price_candidates(anchors, candidates, frame, signal, first, tolerance, absolute):
    if not candidates:
        return [], 'no_archive_symbol'
    candidates = [ticker for ticker in candidates if pd.notna(frame.at[signal, ticker])]
    if not candidates:
        return [], 'missing_signal_bar'
    sessions, value, _ = zip(*anchors)
    scales = frame.loc[list(sessions), candidates].to_numpy() / np.asarray(value)[:, None]
    error = np.max(np.abs(scales - 1) if absolute else np.abs(scales / scales[0] - 1), axis=0)
    valid = [(ticker, float(err)) for ticker, err in zip(candidates, error) if err <= tolerance]
    if not valid:
        return [], 'archival_prices_fail_fund_marks'
    return [(ticker, error) for ticker, error in valid if frame.loc[first:signal, ticker].notna().all()], 'incomplete_warmup'


def causal_selections(signal, calendar, spy, funds, holders, aliases, quotes, catalog_keys, protocol):
    cutoff = calendar.at[signal, 'signal_at_utc']
    delta = pd.Timedelta(days=protocol['fresh_days'])
    start = calendar.index.get_loc(signal) - protocol['warmup_sessions'] + 1
    assert start >= 0
    first = calendar.index[start]
    known_spy = at_signal(spy, cutoff)
    latest = known_spy.loc[known_spy.report_date.eq(known_spy.report_date.max())]
    assert latest.accession.nunique() == 1
    named_funds = defaultdict(list)
    for row in at_signal(funds, cutoff).itertuples(index=False):
        if row.shares > 0 and row.price_usd > 0:
            named_funds[row.issuer_key].append(row)
    fresh_name = defaultdict(list)
    recent_holder = without_revisions(at_signal(holders, cutoff))
    for row in recent_holder.loc[recent_holder.report_date.ge(signal - delta)].itertuples(index=False):
        fresh_name[row.issuer_key].append(row)
    fresh_alias = at_signal(aliases, cutoff)
    fresh_alias = fresh_alias.loc[fresh_alias.available_at_utc.ge(cutoff - delta)]
    by_name = dict(tuple(fresh_alias.groupby('issuer_key')))
    alias_symbol_to_names = fresh_alias.groupby('ticker_key').issuer_key.nunique()
    common_name = latest.issuer_key.value_counts()
    results = []
    for position in latest.itertuples(index=False):
        name = position.issuer_key
        row = {'signal_date': signal, 'issuer_name': position.issuer_name, 'issuer_key': name,
               'membership_accession': position.accession, 'membership_available_at_utc': position.available_at_utc,
               'first_warmup_bar': first, 'dated_symbol': None, 'security_id': None,
               'cusip_status': 'name_ambiguous', 'johnbrick_status': 'identity_unavailable',
               'cmu_dated_status': 'identity_unavailable', 'cmu_catalog_status': 'identity_unavailable'}
        results.append(row)
        if common_name.at[name] != 1:
            continue
        observed = fresh_name[name]
        identifiers = {item.cusip for item in observed}
        if len(identifiers) != 1:
            row['cusip_status'] = 'missing_cusip' if not identifiers else 'conflicting_cusips'
            continue
        cusip = identifiers.pop()
        evidence = max(observed, key=lambda item: (item.report_date, item.available_at_utc, item.accession, item.line_no))
        row.update(security_id=f'CUSIP.{cusip}', cusip_status='identified', cusip_accession=evidence.accession,
                   cusip_line=int(evidence.line_no), cusip_available_at_utc=evidence.available_at_utc)
        symbols = by_name.get(name)
        dated_symbol = None
        if symbols is not None and symbols.ticker_key.nunique() == 1:
            symbol = symbols.sort_values(['report_date', 'available_at_utc', 'accession', 'line_no']).iloc[-1]
            conflicting_report = observed and any(
                getattr(item, 'ticker', None) is not None and pd.notna(item.ticker) and
                frozen.symbol_key(item.ticker) != symbol.ticker_key for item in observed)
            if alias_symbol_to_names.at[symbol.ticker_key] == 1 and not conflicting_report:
                dated_symbol = symbol.ticker_key
                row.update(dated_symbol=symbol.ticker, symbol_accession=symbol.accession,
                           symbol_line=int(symbol.line_no), symbol_available_at_utc=symbol.available_at_utc)
        prior_marks = [item for item in named_funds[name] if item.report_date <= signal]
        anchors, reason = fund_anchors(prior_marks, calendar.index, first, protocol['relative_tolerance'])
        for lane, (frame, symbol_map, absolute) in quotes.items():
            status = lane + '_status'
            candidates = catalog_keys.get(name, ()) if lane == 'cmu_catalog' else symbol_map.get(dated_symbol, ())
            row[status] = 'missing_dated_symbol'
            if lane != 'cmu_catalog' and dated_symbol is None:
                continue
            if lane == 'cmu_catalog' and len(candidates) != 1:
                row[status] = 'no_unique_catalog_name'
                continue
            row[status] = reason
            if anchors is None:
                continue
            selected, error = price_candidates(anchors, candidates, frame, signal, first,
                                               protocol['relative_tolerance'], absolute)
            row[status] = error if not selected else 'ambiguous_archive_series'
            if len(selected) == 1:
                ticker, relative_error = selected[0]
                row.update({status: 'matched', lane + '_ticker': ticker, lane + '_error': relative_error,
                            'anchor_dates': '|'.join(str(item[0].date()) for item in anchors),
                            'anchor_accessions': '|'.join(item[2] for item in anchors),
                            'anchor_fund_prices': '|'.join(map(str, (item[1] for item in anchors)))})
    result = pd.DataFrame(results)
    for lane in quotes:
        selected = result.loc[result[lane + '_status'].eq('matched')]
        if not selected.empty:
            conflicts = selected.duplicated('security_id', keep=False) | selected.duplicated(lane + '_ticker', keep=False)
            result.loc[selected.index[conflicts], lane + '_status'] = 'same_date_key_or_series_conflict'
    return result


def archive_symbols(columns):
    result = defaultdict(list)
    for ticker in sorted(columns):
        result[frozen.symbol_key(ticker)].append(ticker)
    return result


def additions(panel, base, adjusted):
    present = set(zip(base.signal_date, base.security_id))
    existing = (base.assign(ticker_key=base.ticker.map(frozen.symbol_key))
                .groupby('signal_date')[['ticker_key', 'provider_ticker']].agg(set))
    matched = panel.loc[panel.johnbrick_status.eq('matched')].copy()
    matched['prior_status'] = 'candidate'
    features = []
    for index, row in matched.iterrows():
        if (row.signal_date, row.security_id) in present:
            matched.at[index, 'prior_status'] = 'existing_key'
            continue
        old = existing.loc[row.signal_date]
        if frozen.symbol_key(row.dated_symbol) in old.ticker_key or row.johnbrick_ticker in old.provider_ticker:
            matched.at[index, 'prior_status'] = 'prior_series_or_symbol_conflict'
            continue
        values = adjusted.loc[row.first_warmup_bar:row.signal_date, row.johnbrick_ticker].to_numpy()
        assert len(values) == 253 and np.isfinite(values).all()
        values_by_metric = {}
        for lag in (21, 63, 126, 252):
            values_by_metric[f'momentum_{lag}'] = float(values[-1] / values[-lag - 1] - 1)
        for lag in (21, 63):
            values_by_metric[f'volatility_{lag}_annualized'] = float(np.std(values[-lag:] / values[-lag-1:-1], ddof=1)*np.sqrt(252))
        values_by_metric['drawdown_252'] = float(values[-1] / max(values[-252:]) - 1)
        features.append({'row': index, **values_by_metric})
    fresh = matched.loc[matched.prior_status.eq('candidate')].copy()
    if features:
        fresh = fresh.join(pd.DataFrame(features).set_index('row'))
    return fresh, matched


def main():
    started = datetime.now(timezone.utc).isoformat()
    RAW.mkdir(parents=True, exist_ok=True)
    protocol = read_json(OUT / 'protocol.json')
    calendar = calendar_before_signals(protocol['period_start'], protocol['signal_end'])
    monthly = calendar.loc[protocol['signal_start']:protocol['signal_end']]
    signals = monthly.index[monthly.is_month_end]
    cmu, names, cmu_stats, cmu_inputs = read_cmu(calendar)
    catalog_keys = defaultdict(list)
    for ticker, company in names.items():
        if ticker in cmu.columns:
            catalog_keys[issue_key(company)].append(ticker)
    vanguard_state, new_funds, receipts = read_sec()
    mutual, old_spy, _, old_hashes = read_reports(read_json(FOLLOW), protocol['signal_end'])
    anchor, anchor_receipts = reconcile_anchor()
    spy = pd.concat([old_spy, anchor], ignore_index=True)
    for frame in (mutual, spy):
        frame['issuer_key'] = frame.issuer_name.map(issue_key)
    mutual['ticker_key'] = mutual.ticker.map(frozen.symbol_key, na_action='ignore')
    mutual = mutual.assign(source='mutual', adds_holdings=False)
    aliases = pd.concat([mutual.loc[mutual.ticker.notna()], pd.read_parquet(PROSPECTUSES)], ignore_index=True)
    holders = pd.concat([mutual, vanguard_state], ignore_index=True)
    previous_sources = read_json(ROUND2 / 'protocol.json')['sources']
    old_funds, _, previous_receipts = verified_valuations(previous_sources, spy, calendar, protocol['relative_tolerance'])
    funds = pd.concat([old_funds, new_funds.loc[~new_funds.accession.isin(old_funds.accession)]], ignore_index=True)
    funds = funds.loc[~funds.duplicated(['accession', 'issuer_key'], keep=False)]
    prices, john_symbols = frozen.load_quotes(calendar, aliases, frozen.load_json('protocol.json'))
    cmu_symbols = archive_symbols(cmu.columns)
    routes = {'johnbrick': (prices['close'], john_symbols, False), 'cmu_dated': (cmu, cmu_symbols, True),
              'cmu_catalog': (cmu, cmu_symbols, True)}
    panels = []
    for signal in signals:
        frame = causal_selections(signal, calendar, spy, funds, holders, aliases, routes, catalog_keys, protocol)
        cutoff = calendar.at[signal, 'signal_at_utc']
        date_prefix = {lane: (prices.loc[:signal], providers, absolute)
                       for lane, (prices, providers, absolute) in routes.items()}
        prefix = causal_selections(signal, calendar.loc[:signal], *(at_signal(data, cutoff)
                                    for data in (spy, funds, holders, aliases)), date_prefix, catalog_keys, protocol)
        pd.testing.assert_frame_equal(frame, prefix)
        panels.append(frame)
    panel = pd.concat(panels, ignore_index=True)
    prior_columns = KEYS + ['ticker', 'provider_ticker']
    baseline = pd.concat([pd.read_parquet(BASE, columns=prior_columns, filters=[('signal_date', '<=', signals[-1])]),
                          pd.read_csv(ROUND2 / 'additional_admissions.csv', usecols=prior_columns, parse_dates=['signal_date'])],
                         ignore_index=True)
    assert not baseline.duplicated(KEYS).any()
    fresh, compared = additions(panel, baseline, prices['adj_close'])
    cover = pd.DataFrame(index=signals)
    cover['prior_admissions'] = baseline.groupby('signal_date').size()
    cover['added_johnbrick'] = fresh.groupby('signal_date').size()
    cover['total_if_adopted'] = cover.prior_admissions.add(cover.added_johnbrick.fillna(0))
    cover['disclosed_stock_rows'] = panel.groupby('signal_date').size()
    cover['unique_cusip'] = panel.loc[panel.cusip_status.eq('identified')].groupby('signal_date').size()
    cover['dated_symbol_with_cusip'] = panel.loc[panel.dated_symbol.notna()].groupby('signal_date').size()
    for lane in routes:
        cover[f'{lane}_matched'] = panel.loc[panel[lane + '_status'].eq('matched')].groupby('signal_date').size()
    cmu_complete = cmu.notna().rolling(protocol['warmup_sessions']).sum().eq(protocol['warmup_sessions'])
    cover['cmu_archive_complete_series'] = cmu_complete.sum(axis=1).loc[signals]
    cover = cover.fillna(0).astype(int)
    cmu_day_counts = cmu.notna().sum(axis=1).rename('cmu_usable_tickers').rename_axis('date').reset_index()
    date_comparisons = separate_13f_date_check(holders, cmu, aliases, calendar, protocol['relative_tolerance'])
    date_summary = (date_comparisons.groupby(['source', 'accession', 'report_date', 'matches']).size()
                    .unstack(fill_value=0).reset_index())
    outputs = {'coverage.csv': cover.reset_index(names='signal_date'), 'security_dispositions.csv': panel,
               'additional_analytical_rows.csv': fresh, 'prior_overlap.csv': compared[KEYS + ['prior_status', 'johnbrick_ticker']],
               'cmu_daily_coverage.csv': cmu_day_counts, 'date_13f_checks.csv': date_comparisons,
               'date_13f_summary.csv': date_summary}
    for name, data in outputs.items():
        data.to_csv(OUT / name, index=False, lineterminator='\n')
    inputs = [Path(__file__), OUT / 'protocol.json', BASE, FOLLOW, PROSPECTUSES, frozen.SESSIONS,
              frozen.ARCHIVE, frozen.NONTRADE, ROUND2 / 'additional_admissions.csv', *cmu_inputs]
    inputs += [ROOT / name for name in sorted({row['edgar_index'] for row in receipts})]
    result = read_json(ROOT / 'research/contracts/experiment_template.json')
    result.update(run_id=protocol['id'], status='completed_panel_audit', stage='development', question_id='S02',
                  reason_for_run=protocol['purpose'], protocol_id=protocol['id'], configuration=protocol,
                  started_at=started, ended_at=datetime.now(timezone.utc).isoformat(),
                  input_hashes={path.relative_to(ROOT).as_posix(): digest(path) for path in inputs} | old_hashes,
                  outputs={name: digest(OUT / name) for name in outputs}, sec_receipts=receipts,
                  prior_anchor_receipts={'spy': anchor_receipts, 'other_funds': previous_receipts},
                  cmu_stats=dict(cmu_stats), cmu_url=CMU + 'history.tar.gz',
                  metrics={'new_rows': len(fresh), 'prefix_checks': len(signals), 'first_date': cover.iloc[0].to_dict(),
                           'covered_dates_above_target': int(cover.total_if_adopted.ge(protocol['coverage_target']).sum()),
                           'models_fitted': 0, 'labels_calculated': 0})
    (OUT / 'run.json').write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(cover.to_string())


if __name__ == '__main__':
    main()
