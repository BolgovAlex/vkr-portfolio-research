"""Compare the long M03 tapes before and after the researched cash-event edition."""

from argparse import ArgumentParser
import gzip
import json
from pathlib import Path

from tools.s09 import m03_long_actions as actions
from tools.s09 import m03_long_centene as centene
from tools.s09 import m03_long_common as common
from tools.stage_close.s03 import file_info


def tape_edition(tape):
    tape, cash = actions.overlay_for_replay(tape, include_market=True)
    tape, split = centene.apply(tape)
    return tape, {'cash_events': cash, 'centene_split': split, 'code': file_info(Path(__file__))}


def run():
    archive = common.OUT / 'baseline.json.gz'
    first = json.loads(gzip.decompress(archive.read_bytes()))
    result = json.loads(json.dumps(common.run(tape_edition), allow_nan=False))
    assert result['coverage'] == first['coverage']
    end = first['last_common_mark']
    assert result['last_common_mark'] >= end
    for name, method in result['methods'].items():
        for field in ('daily_common', 'orders_common', 'fills_common'):
            stamp = (lambda row: row['date']) if field == 'daily_common' else (lambda row: row[0])
            assert [row for row in method[field] if stamp(row) <= end] == [
                row for row in first['methods'][name][field] if stamp(row) <= end]
    result['prior_edition_common_prefix_verified'] = end
    result['prior_edition'] = file_info(archive)
    return result


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    common.save(run(), 'cash_edition', args.check)


if __name__ == '__main__':
    main()
