"""Audit dated Tape C listing identity and opening status, without opening outcomes."""

from argparse import ArgumentParser
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from zlib import decompressobj

import pandas as pd


BASE = 'https://emi.nasdaq.com/ITCH/Nasdaq%20ITCH/'
SPEC = 'https://nasdaqtrader.com/content/technicalsupport/specifications/dataproducts/NQTVITCHspecification.pdf'
SOURCE_PATHS = (
    'research/data_foundation/s02/admissions.parquet',
    'research/completion/m02_reserved_late_supplement/metadata_candidates.parquet',
)
SIGNAL = '2025-11-28'
PREFIX_BYTES = 1 << 20
DATES = ('112825', '120125', '120825', '120925', '121025', '121125', '010226')
WITNESSES = ('WMT', 'K', 'BRK.B', 'BF.B')


def dated_roster(snapshot):
    admissions, candidates = (snapshot / filename for filename in SOURCE_PATHS)
    by_issue = pd.read_parquet(
        admissions, columns=['security_id', 'ticker', 'signal_at_utc',
                             'ticker_known_at_utc', 'cusip_known_at_utc'],
        filters=[('signal_date', '==', pd.Timestamp(SIGNAL))],
    )
    known = pd.read_parquet(
        candidates, columns=['security_id', 'ticker', 'joint_cfo_and_next_mark'],
        filters=[('signal_date', '==', SIGNAL)],
    )
    assert not by_issue.ticker.duplicated().any()
    assert by_issue.security_id.str.fullmatch(r'CUSIP[.][A-Z0-9*@#]{9}').all()
    for available in ('ticker_known_at_utc', 'cusip_known_at_utc'):
        assert by_issue[available].le(by_issue.signal_at_utc).all()
    roster = by_issue.merge(known, on=['security_id', 'ticker'], validate='one_to_one')
    assert len(roster) == len(by_issue) == len(known) == 442
    assert int(roster.joint_cfo_and_next_mark.sum()) == 287
    return roster


def parse_prefix(body):
    # Nasdaq placed the initial R directory and H trading state spin before market hours.
    plain = decompressobj(wbits=31).decompress(body)
    cursor = 0
    types, directory, opening = Counter(), {}, {}
    control = []
    while cursor + 2 <= len(plain):
        size = int.from_bytes(plain[cursor:cursor + 2], 'big')
        message = plain[cursor + 2:cursor + 2 + size]
        if len(message) != size:
            break
        cursor += 2 + size
        code = message[:1].decode('ascii')
        types[code] += 1
        if code == 'S':
            control.append(message[-1:].decode('ascii'))
        if code not in {'R', 'H'}:
            continue
        locate = int.from_bytes(message[1:3], 'big')
        symbol = message[11:19].decode('ascii').strip()
        value = message[19:20].decode('ascii')
        timestamp = int.from_bytes(message[5:11], 'big')
        if code == 'R':
            assert size == 39 and locate not in directory
            directory[locate] = {
                'symbol': symbol, 'category': value, 'locate': locate, 'time_ns_et': timestamp,
                'authenticity': message[29:30].decode('ascii'),
            }
        else:
            assert size == 25 and locate not in opening
            opening[locate] = (symbol, value)
    assert control == ['O'] and types['R'] and types['H'] and not types['Q']
    assert len({item['symbol'] for item in directory.values()}) == len(directory)
    assert all(directory[loc]['symbol'] == value[0] for loc, value in opening.items())
    return types, {row['symbol']: row for row in directory.values()}, opening


def fetch(day, samples=None):
    url = f'{BASE}S{day}-v50.txt.gz'
    receipt = None if samples is None else samples / f'{day}.json'
    payload = None if samples is None else samples / f'{day}.gz.prefix'
    if receipt is not None and receipt.exists():
        source = json.loads(receipt.read_text(encoding='utf-8'))
        raw = None if source['http'] == 404 else payload.read_bytes()
        if raw is not None:
            assert source['compressed_prefix_sha256'] == sha256(raw).hexdigest()
        return source, raw
    request = Request(url, headers={'Range': f'bytes=0-{PREFIX_BYTES - 1}', 'User-Agent': 'Mozilla/5.0'})
    for attempt in range(3):
        try:
            with urlopen(request, timeout=9) as response:
                raw = response.read(PREFIX_BYTES)
                status, wire_range = response.status, response.headers['Content-Range']
            assert status == 206 and len(raw) == PREFIX_BYTES
            assert wire_range.startswith(f'bytes 0-{PREFIX_BYTES - 1}/')
            source = {'url': url, 'http': status, 'content_range': wire_range,
                      'compressed_prefix_sha256': sha256(raw).hexdigest()}
            break
        except HTTPError as error:
            if error.code == 404:
                source, raw = {'url': url, 'http': 404}, None
                break
            if error.code not in {429, 500, 502, 503, 504} or attempt == 2:
                raise
        except OSError as error:
            if attempt == 2:
                raise RuntimeError(f'Cannot get official source {url}') from error
    if receipt is not None:
        if raw is not None:
            payload.write_bytes(raw)
        receipt.write_text(json.dumps(source), encoding='utf-8')
    return source, raw


def audit(day, roster, samples):
    source, body = fetch(day, samples)
    if body is None:
        return source
    types, directory, opening = parse_prefix(body)
    matched = roster.loc[roster.ticker.isin(directory)].copy()
    matched['listing'] = matched.ticker.map(lambda symbol: directory[symbol]['category'])
    nasdaq = matched.loc[matched.listing.isin(['Q', 'G', 'S'])]
    assert all(directory[symbol]['authenticity'] == 'P' for symbol in nasdaq.ticker)
    initial_states = (opening.get(directory[symbol]['locate'], (None, None))[1] for symbol in nasdaq.ticker)
    return {
        **source,
        'prefix_message_counts': dict(types), 'initial_directory_only': True,
        'roster_ticker_matches': len(matched), 'roster_listings': matched.listing.value_counts().to_dict(),
        'roster_tickers_without_direct_match': sorted(set(roster.ticker) - set(matched.ticker)),
        'roster_nasdaq_primary': len(nasdaq), 'joint_cfo_next_mark_nasdaq_primary': int(nasdaq.joint_cfo_and_next_mark.sum()),
        'roster_nasdaq_initial_trading_action': dict(Counter(value or 'unknown' for value in initial_states)),
        'witnesses': {symbol: directory.get(symbol) for symbol in WITNESSES},
    }


def run(snapshot, samples=None):
    roster = dated_roster(snapshot)
    with ThreadPoolExecutor(max_workers=4) as pool:
        days = dict(zip(DATES, pool.map(lambda day: audit(day, roster, samples), DATES), strict=True))
    assert days['112825']['roster_ticker_matches'] == 440
    assert days['112825']['roster_nasdaq_primary'] == 136
    assert days['112825']['joint_cfo_next_mark_nasdaq_primary'] == 85
    assert days['112825']['roster_nasdaq_initial_trading_action'] == {'T': 136}
    assert days['120125']['http'] == days['010226']['http'] == 404
    assert days['120825']['witnesses']['WMT']['category'] == 'N'
    assert days['120925']['witnesses']['WMT']['category'] == 'Q'
    assert days['121025']['witnesses']['K']['category'] == 'N'
    assert days['121125']['witnesses']['K'] is None
    return {
        'signal': SIGNAL, 'scheduled_execution': '2025-12-01', 'last_reserved_execution': '2026-01-02',
        'frozen_roster': 442, 'conditional_joint_candidates': 287,
        'source_specification': SPEC,
        'source_sha256': {name: sha256((snapshot / name).read_bytes()).hexdigest() for name in SOURCE_PATHS},
        'dates_mmddyy': days,
        'scope': 'Only exchange R/H opening spin from compressed bytes 0-1048575; no Q closing crosses, quote values, or strategy outcomes. R carries a per-session Stock Locate and symbol, not a CUSIP. CUSIP and ticker date come from frozen S02. The samples of Dec 8–11 corroborate identity changes only. Do not backfill Dec 1 or Jan 2 from them. Opening T is not a closing executable state.',
        'listing_transfer': {'security': 'CUSIP.931142103', 'ticker': 'WMT',
                             'XNYS_through': '2025-12-08', 'XNAS_from': '2025-12-09',
                             'source': 'https://www.sec.gov/Archives/edgar/data/104169/000010416925000199/form8-axdecember2025.htm'},
        'cash_right': {'security': 'CUSIP.487836108', 'ticker': 'K', 'date': '2025-12-11',
                       'right_usd_per_share': '83.50', 'cash_available_on': None,
                       'market_status': 'NYSE halted before market open on merger day',
                       'source': 'https://www.sec.gov/Archives/edgar/data/55067/000119312525319185/xslSCHEDULE_13D_X01/primary_doc.xml',
                       'cusip_source': 'https://www.sec.gov/Archives/edgar/data/1188365/000119312525319185/primary_doc.xml',
                       'payment_terms_source': 'https://www.sec.gov/Archives/edgar/data/55067/000119312524200233/d884455dex21.htm',
                       'payment_terms_section': '3.2(e), as promptly as practicable; no exact date for book-entry shares'},
        'aliases_excluded_from_direct_join': {
            'BRK-B': {'security': 'CUSIP.084670702', 'observed_variant': 'BRK.B'},
            'BF-B': {'security': 'CUSIP.115637209', 'observed_variant': 'BF.B'},
        },
        'strict_ledger_admission_delta': 0,
    }


if __name__ == '__main__':
    p = ArgumentParser(description=__doc__)
    p.add_argument('snapshot', type=Path)
    p.add_argument('--check', type=Path)
    p.add_argument('--samples', type=Path)
    args = p.parse_args()
    if args.samples is not None:
        args.samples.mkdir(exist_ok=True)
    result = run(args.snapshot, args.samples)
    if args.check:
        assert result == json.loads(args.check.read_text(encoding='utf-8'))
        print('Tape C: dated directory, status spin and scope verified')
    else:
        print(json.dumps(result, indent=2, sort_keys=True, ensure_ascii=False))
