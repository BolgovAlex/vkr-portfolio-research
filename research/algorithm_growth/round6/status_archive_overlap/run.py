"""Match the S09 off-roster status gaps to published Nasdaq ITCH sample dates."""

from argparse import ArgumentParser
from collections import Counter
from datetime import datetime
import json
from pathlib import Path, PurePosixPath
import re
from urllib.parse import urljoin

from research.algorithm_growth.round6.coverage import valuation_ceiling as baseline


HERE = Path(__file__).resolve().parent
INDEX = HERE / 'nasdaq_index.html'
RESULT = HERE / 'result.json'
INDEX_URL = 'https://emi.nasdaq.com/ITCH/Nasdaq%20ITCH/'


def listed_itch_files():
    samples = {}
    month_day_only = {}
    for link in re.findall(r'href="([^"]+)"', INDEX.read_text(), flags=re.IGNORECASE):
        name = PurePosixPath(link).name
        for pattern, date_format in ((r'(\d{8})\.NASDAQ_ITCH50\.gz', '%m%d%Y'),
                                     (r'S(\d{6})-v50\.txt\.gz', '%m%d%y')):
            match = re.fullmatch(pattern, name)
            if match:
                day = datetime.strptime(match.group(1), date_format).date().isoformat()
                assert day not in samples
                samples[day] = urljoin(INDEX_URL, link)
        match = re.fullmatch(r'itch50_(\d{2})_(\d{2})\.gz', name)
        if match:
            month_day_only['-'.join(match.groups())] = urljoin(INDEX_URL, link)
    assert samples
    return dict(sorted(samples.items())), dict(sorted(month_day_only.items()))


def audit():
    aon = baseline.aon
    protocol, marks, native_moves, settings = aon.coverage_inputs()
    settings['include_missing_hold_marks'] = False
    snapshot = aon.coverage.run(
        aon.ROOT, protocol, valuation_paths=(*marks, aon.MARKS, baseline.early.MARKS,
                                            baseline.late.MARKS, baseline.latest.MARKS),
        identity_path=(native_moves, aon.MOVE_TERMS), include_missing_trade_states=True, **settings,
    )
    gaps = snapshot['missing_off_roster_trade_states']
    counts = Counter(day for day, _ in gaps)
    baseline_result = json.loads(baseline.RESULT.read_text())
    assert len(gaps) == baseline_result['unique_missing_checks']['off_roster_missing_trade_state']
    samples, month_day_only = listed_itch_files()
    overlap = sorted(samples.keys() & counts.keys())
    partial_overlap = sorted({day[5:] for day in counts} & month_day_only.keys())
    return {
        'coverage_reference_sha256': aon.coverage.digest(baseline.RESULT),
        'directory_url': INDEX_URL,
        'directory_sha256': aon.coverage.digest(INDEX),
        'unique_missing_status_keys': len(gaps),
        'missing_status_dates': len(counts),
        'status_gap_counts_by_date': dict(sorted(counts.items())),
        'listed_dated_nasdaq_itch50': samples,
        'listed_month_day_without_year': month_day_only,
        'dates_with_listed_itch50': overlap,
        'may_overlap_without_year': partial_overlap,
        'status_keys_on_matching_dates': sum(counts[day] for day in overlap),
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    payload = json.dumps(audit(), indent=2, ensure_ascii=False) + '\n'
    if args.check:
        assert RESULT.read_text() == payload
    print(payload, end='')


if __name__ == '__main__':
    main()
