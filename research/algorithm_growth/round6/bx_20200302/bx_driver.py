#!/usr/bin/env python3
"""Reproduce the 2020-03-02 BX ITCH status and trade diagnostic."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ARCHIVE_SHA = 'e331739ab0345c8183fde1a465f2935477fa569c3943ee012df1207831a35d94'
TARGETS_SHA = '5394e80cba61854a91a9a7e942935f3b8d2ae9e702beb37ff3a6fd4f2fde0175'
IDENTITY_SHA = 'e012da585c658c1acb79ab1e0df50b74310460fef158bd29a82b3d98e38a808a'
GAPS_SHA = '23ea81d55e6f0329c596be741fa76af4122d7c44364e27e8abf68fc90a6fa1e9'
CUTOFF = 16 * 3600 * 10**9


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for b in iter(lambda: f.read(8 * 1024 * 1024), b''):
            h.update(b)
    return h.hexdigest()


def time_et(value):
    seconds, nanos = divmod(value, 10**9)
    hours, seconds = divmod(seconds, 3600)
    minutes, seconds = divmod(seconds, 60)
    return f'{hours:02}:{minutes:02}:{seconds:02}.{nanos:09}'


def require(ok, message):
    if not ok:
        raise ValueError(message)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--input', type=Path, required=True, help='complete Nasdaq BX gzip')
    p.add_argument('--check', action='store_true', help='compare with saved bx_result.json')
    a = p.parse_args()
    source = a.input.resolve()
    targets_path = HERE / 'targets.json'
    identity_path = HERE / 'identity.json'
    gap_path = HERE / 'gap_replay.json'
    require(source.stat().st_size == 1503031926 and sha(source) == ARCHIVE_SHA, 'archive length/hash mismatch')
    require(sha(targets_path) == TARGETS_SHA and sha(identity_path) == IDENTITY_SHA and sha(gap_path) == GAPS_SHA, 'target/identity/gap receipt differs')
    targets = json.loads(targets_path.read_text())
    identities = json.loads(identity_path.read_text())
    rows = targets['rows']
    gaps = json.loads(gap_path.read_text())
    require(gaps['date'] == '2020-03-02' and gaps['all_unique_missing'] == 668
            and gaps['dated_gap_keys'] == 23 and gaps['security_ids'] == sorted(r['security_id'] for r in rows)
            and gaps['targets_sha256'] == TARGETS_SHA, 'gap replay differs')
    require(len(rows) == 23 and len({r['security_id'] for r in rows}) == 23
            and len({r['symbol'] for r in rows}) == 23, 'target universe is not 23 unique keys')
    identity_by_id = {r['security_id']:r for r in identities['rows']}
    require(set(identity_by_id) == {r['security_id'] for r in rows}, 'identity universe differs')
    with tempfile.TemporaryDirectory(prefix='s09-bx-') as tmp:
        tmp = Path(tmp)
        tsv = tmp / 'targets.tsv'
        tsv.write_text(''.join(f"{r['symbol']} {r['security_id']} {r['prior_signal']}\n" for r in rows))
        exe, out = tmp/'bx', tmp/'raw.jsonl'
        subprocess.run(['clang++','-O3','-std=c++17','-Wall','-Wextra',str(HERE/'bx.cpp'),'-lz','-o',str(exe)],check=True)
        process = subprocess.run([str(exe),str(source),str(tsv),str(out)],check=False)
        with out.open() as f:
            run = json.loads(next(f))
            symbols = [json.loads(line) for line in f]
    checks = {
        'sample_gzip_and_observed_record_framing_ok': process.returncode == 0 and run['errors'] == 0 and run['gzip_status'] == 0,
        'end_of_messages_final': run['start_count'] == run['system_start_count'] == run['end_count'] == 1 and run['after_end'] == 0 and run['last'] == 'S' and run['last_code'] == 'C',
        'sample_record_and_bytes_match_first_run': run['records'] == 109386091 and run['uncompressed_bytes'] == 3280036325,
        'sample_ends_without_empty_frame': run['empty_frames_seen'] == 0 and run['last_system_frame_hex'] == '000c53000000003e7b7718ba3a43',
        '23_directory_symbols_and_no_conflicts': len(symbols)==23 and all(s['locate']>=0 and s['mismatch']==0 and len(s['R'])==1 for s in symbols),
    }
    failed = [k for k,v in checks.items() if not v]
    require(not failed,'failed checks: '+', '.join(failed))
    for key in ('system_start_ts_ns','market_open_ts_ns','market_end_ts_ns'):
        run[key+'_ET'] = time_et(run[key])
    for s in symbols:
        identity = identity_by_id[s['security_id']]
        s['identity'] = {'prior_signal':identity['prior_signal'],
                         'bracketed_13f_same_issuer_class':bool(identity['13f_same_name_class']),
                         'prior_dated_identity':identity['prior_dated_identity']}
        for key in ('R','H','h','P_examples'):
            for e in s[key]: e['ts_ET'] = time_et(e['ts_ns'])
        before=[e for e in s['H'] if e['ts_ns'] < CUTOFF]
        s['last_H_before_cutoff'] = before[-1] if before else None
        s['H_transition_after_initial_before_cutoff'] = len(before)>1
        s['last_minute_uncancelled_P'] = s['P_in_last_minute'] - s['P_cancelled']
    selected = [s for s in symbols if s['identity']['prior_dated_identity']]
    summary = {
        'targets':len(symbols), 'initial_H_T_before_system_start':sum(bool(s['H']) and s['H'][0]['value']=='T' and s['H'][0]['ts_ns'] < run['system_start_ts_ns'] for s in symbols),
        'H_transition_after_initial_before_cutoff':sum(s['H_transition_after_initial_before_cutoff'] for s in symbols),
        'h_messages_total':sum(len(s['h']) for s in symbols),
        'symbols_with_P_in_last_minute':sum(s['last_minute_uncancelled_P']>0 for s in symbols),
        'symbols_without_P_in_last_minute':[s['symbol'] for s in symbols if not s['last_minute_uncancelled_P']],
        'P_cancelled_in_last_minute':sum(s['P_cancelled'] for s in symbols),
        'same_issuer_class_13f_both_sides':sum(s['identity']['bracketed_13f_same_issuer_class'] for s in symbols),
        'without_same_13f_issuer_class':[s['symbol'] for s in symbols if not s['identity']['bracketed_13f_same_issuer_class']],
        'prior_dated_identity_count':len(selected), 'prior_dated_identity_symbols':[s['symbol'] for s in selected],
    }
    result = {
        'source':{'date':'2020-03-02','archive':source.name,'bytes':source.stat().st_size,'sha256':ARCHIVE_SHA,
          'url':'https://emi.nasdaq.com/ITCH/Nasdaq%20BX%20ITCH/March%2020/S030220-v50-bx.txt.gz',
          'receipt':'bx_20200302.headers','specification':'https://www.nasdaqtrader.com/content/technicalsupport/specifications/dataproducts/BXTVITCHSpecification.pdf',
          'framing':'https://nasdaqtrader.com/content/technicalSupport/specifications/dataproducts/binaryfile.pdf',
          'binaryfile_empty_terminator_present':bool(run['empty_frames_seen']),
          'completeness':'The gzip object was read to EOF; the required BinaryFILE empty end record is absent, so session completeness is unverified'},
        'method':{'targets':'23 development gap keys recovered from frozen S09; latest known S02 signal ticker, not necessarily an exit-date identity',
          'cutoff_ET':'16:00:00 exclusive for H and P; full file read for later B',
          'H':'H/P denote halt or pause across SRO; Q quote only; T explicitly means trading on BX. Source does not assert SIP publication or listing-market trading status',
          'h':'operational action on the identified market only, separately from H',
          'P':'non-cross trade involving nondisplayed orders on BX; side is fixed B and is not direction; reference number zero; no sale condition or strategy order identity',
          'broken':'exclude a P match if B references the same match on the symbol anywhere in the file',
          'timestamp':'BX message timestamp in ns since midnight; source timestamp is not independent SIP publication time',
          'source_kind':None,'sell_reference_supported':False,'diagnostic_only':True,
          'audit_cpp_sha256':sha(HERE/'bx.cpp'),'driver_sha256':sha(Path(__file__)),
          'targets_sha256':TARGETS_SHA,'identity_sha256':IDENTITY_SHA,'gap_replay_sha256':GAPS_SHA},
        'checks':checks,'run':run,'summary':summary,'targets':symbols,
    }
    data=(json.dumps(result,indent=2,ensure_ascii=False)+'\n').encode()
    if a.check:
        require((HERE/'bx_result.json').read_bytes()==data,'byte comparison failed')
        print('bx_result.json: byte-for-byte match',file=sys.stderr)
    else:
        sys.stdout.buffer.write(data)
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (OSError,ValueError,KeyError,subprocess.SubprocessError) as error:
        print(f'audit failed: {error}',file=sys.stderr)
        raise SystemExit(1)
