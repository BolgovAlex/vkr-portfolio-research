"""Run a separate locked sample with a feasible start for rejected Markowitz weights."""

import argparse
from pathlib import Path
from unittest.mock import patch

from threadpoolctl import threadpool_limits
from tools.s09 import fixed_cohort_validation as previous
from tools.s09 import recover_fixed_cohort as correction
from tools.stage_close.s03 import file_info, load_json

ALLOCATION = correction.ALLOCATION
ORIGINAL = previous.original
PROTOCOL = ORIGINAL.OUT / 'validation_feasible_start_protocol.json'
PREVIOUS_LOCK = ORIGINAL.OUT / 'validation_lock.json'


def setup():
    with patch.object(previous, 'PROTOCOL', PROTOCOL):
        state = previous.setup()
    lock = state[-1]
    assert not set(map(tuple, lock['draws'])) & set(map(tuple, load_json(PREVIOUS_LOCK)['draws']))
    lock['code'].append(file_info(Path(__file__)))
    lock['source'].append(file_info(PREVIOUS_LOCK))
    return state


def initialize(expected):
    state = setup()
    if state[-1] != expected:
        raise ValueError('Frozen feasible-start inputs differ')
    ORIGINAL.CONTEXT = state


def play(index):
    objective_factory = ALLOCATION._objective_and_gradient
    restore = correction.restore_feasibility
    objective = None

    def remember_objective(method, *args, **kwargs):
        nonlocal objective
        result = objective_factory(method, *args, **kwargs)
        objective = result if method == 'markowitz' else None
        return result

    def attempt(initial, feasible, bounds, constraints):
        candidate, note = restore(initial, feasible, bounds, constraints)
        initial_violation = max(note['max_linear_error'], note['max_box_error'])
        if initial_violation <= correction.MAX_REPAIR_VIOLATION:
            return candidate, note
        if objective is None:
            raise RuntimeError('Feasible-start fallback needs a Markowitz objective')
        repaired = correction.frank_wolfe_quadratic(objective, feasible, bounds, constraints)
        return repaired.x, {**note, 'feasible_start_fallback': True,
                            'frank_wolfe_iterations': repaired.nit, 'frank_wolfe_stop': repaired.success}

    with patch.object(ALLOCATION, '_objective_and_gradient', remember_objective), \
            patch.object(correction, 'restore_feasibility', attempt):
        return correction.replay_failure(index)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('lock', type=Path)
    parser.add_argument('--freeze', action='store_true')
    parser.add_argument('--checkpoints', type=Path)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--workers', type=int, default=4)
    args = parser.parse_args()
    with threadpool_limits(1):
        lock = setup()[-1]
        if args.freeze:
            if args.lock.exists():
                raise FileExistsError(args.lock)
            ORIGINAL.write_json(args.lock, lock)
            return
        if args.checkpoints is None or args.output is None:
            parser.error('both --checkpoints and --output are required to run')
        if args.output.exists():
            raise FileExistsError(args.output)
        if load_json(args.lock) != lock:
            raise ValueError('Frozen feasible-start inputs differ')
        with patch.object(ORIGINAL, 'PROTOCOL', PROTOCOL), patch.object(ORIGINAL, 'initialize', initialize), \
                patch.object(ORIGINAL, 'play', play):
            ORIGINAL.run(lock, args.checkpoints.resolve(), args.output, args.workers)


if __name__ == '__main__':
    main()
