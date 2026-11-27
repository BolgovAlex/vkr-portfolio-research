"""Evaluate the fixed numerical rule on new draws from the same conditional law."""

import argparse
from pathlib import Path
from unittest.mock import patch

from threadpoolctl import threadpool_limits

from tools.s09 import fixed_cohort_risk as original
from tools.s09 import recover_fixed_cohort as correction
from tools.stage_close.s03 import file_info, load_json


BASE_PROTOCOL = original.PROTOCOL
PROTOCOL = original.OUT / "validation_protocol.json"
FIELDS = {"id", "draw_seed", "paired_interval_seed"}


def setup():
    design = load_json(BASE_PROTOCOL)
    validation = load_json(PROTOCOL)
    assert set(design) == set(validation)
    assert {k: v for k, v in design.items() if k not in FIELDS} == {k: v for k, v in validation.items() if k not in FIELDS}
    assert all(design[k] != validation[k] for k in FIELDS)
    with patch.object(original, "PROTOCOL", PROTOCOL):
        state = original.setup()
    lock = state[-1]
    assert not {tuple(draw) for draw in lock["draws"]} & {
        tuple(draw) for draw in load_json(original.OUT / "lock.json")["draws"]
    }
    lock["code"].extend([file_info(Path(__file__)), file_info(Path(correction.__file__))])
    return state


def initialize(expected):
    state = setup()
    if state[-1] != expected:
        raise ValueError("Frozen validation input or source differs")
    original.CONTEXT = state


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("lock", type=Path)
    parser.add_argument("--freeze", action="store_true")
    parser.add_argument("--checkpoints", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    with threadpool_limits(1):
        lock = setup()[-1]
        if args.freeze:
            if args.lock.exists():
                raise FileExistsError(args.lock)
            original.write_json(args.lock, lock)
            return
        if args.checkpoints is None or args.output is None:
            parser.error("both --checkpoints and --output are required to run")
        if load_json(args.lock) != lock:
            raise ValueError("Frozen validation input or source differs")
        with patch.object(original, "PROTOCOL", PROTOCOL), patch.object(original, "initialize", initialize), \
                patch.object(original, "play", correction.replay_failure):
            original.run(lock, args.checkpoints.resolve(), args.output, args.workers)


if __name__ == "__main__":
    main()
