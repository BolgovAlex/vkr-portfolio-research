"""Load pinned native M03 functions without the unavailable wide-panel loaders."""

import ast
from hashlib import sha1, sha256
import json
from pathlib import Path
from types import ModuleType, SimpleNamespace
import sys
from unittest.mock import patch

import numpy as np

HERE = Path(__file__).resolve().parent
NATIVE = HERE / 'native'
PINS = {
    'tools/s09/wide_2020_risk_gate.py': '0584363ca9acabf471b69291fbb3d8e1de0d6feb',
    'tools/s09/m03_wide_development.py': '11a60ef3126c9027ce2d91e56311a1d9696b387c',
    'tools/s06_paths.py': '7d987b9205eb69c6d68cf16d66bf9761a54daa5e',
    'tools/s06_scenarios.py': 'fb39d133e1ed13f06188c2fcd2a221dd92180991',
    'tools/s07/allocation.py': 'afb27d2282eb5c3f56047139a5a7196d25b54169',
    'tools/s07/path_allocation.py': 'a3210268ebe3568b8d256b7d1cc67debda15c3cc',
    'tools/s08/risk.py': '72c085ec7a464a31a0bc28714e29cd63966f6f57',
    'tools/s09/wide_2020_first_trade.py': '1fa42a7dbf0bed04f2d56217f29150053da7ee84',
    'research/studies/path_allocation/protocol.json': '65eae55383a7d33c65163489de316edb1fe741d0',
    'research/stages/s06/scenarios/protocol.json': 'fb8ad6900fef4545fef109c523cceda6a9f00a59',
    'research/completion/wide_2020_risk_gate_protocol.json': 'ceeb9859a5d79c89a5790cbcd1016c70a839c96a',
}


def resolve(path, repo):
    candidate = repo / path if repo else None
    file = candidate if candidate and candidate.is_file() else NATIVE / path
    data = file.read_bytes()
    digest = sha1(f'blob {len(data)}\0'.encode() + data).hexdigest()
    if digest != PINS[path]:
        raise ValueError(f'Pinned native object mismatch for {path}: {digest}')
    return file, data


def parse(path, repo):
    return json.loads(resolve(path, repo)[1])


def load_module(path, repo, members=None, **bindings):
    file, source = resolve(path, repo)
    module = ModuleType('h51_' + file.stem)
    module.__file__ = str(file)
    vars(module).update(bindings)
    sys.modules[module.__name__] = module
    if members is None:
        code = compile(source, str(file), 'exec')
    else:
        tree = ast.parse(source, filename=str(file))
        found = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
        target = ast.Module([found[name] for name in members], type_ignores=[])
        code = compile(target, str(file), 'exec')
    exec(code, vars(module))
    return module


def conditional_blocks(repo, harness, **bindings):
    file = harness.source_path('tools/s09/conditional_path_2020.py', repo)
    tree = ast.parse(file.read_bytes(), filename=str(file))
    match, = (node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == 'blocks')
    scope = {'np': np, **bindings}
    exec(compile(ast.Module([match], type_ignores=[]), str(file), 'exec'), scope)
    return scope['blocks']


def native(repo, harness, modules, origin):
    from collections import defaultdict
    from decimal import Decimal

    engine, verifier, _, sizing = modules
    source = load_module('tools/s06_scenarios.py', repo, ['recenter_returns', 'joint_blocks'], np=np)
    levels = load_module('tools/s06_paths.py', repo, ['path_factors'], np=np)
    tail = load_module('tools/s07/path_allocation.py', repo, ['tail_weights', 'tail_average'], np=np)
    allocation = load_module('tools/s07/allocation.py', repo)
    risk = load_module('tools/s08/risk.py', repo)
    hashes = load_module('tools/s09/wide_2020_first_trade.py', repo, ['ledger_hash'], sha256=sha256, json=json)
    replay = SimpleNamespace(ENGINE=engine, VERIFIER=verifier, joint=SimpleNamespace(MARK='nominal_close_candidate_usd'),
                             blocks=conditional_blocks(repo, harness, s06_scenarios=source), s06_paths=levels,
                             path_allocation=tail, allocation=allocation, risk=risk, **{
                                 name: sizing[name] for name in ('nominal_orders', 'independent_orders')})
    gate = load_module('tools/s09/wide_2020_risk_gate.py', repo,
                       ['design_for', 'projected', 'array_weights', 'risk_stats', 'admissible', 'assess',
                        'all_admissible', 'choose_orders', 'positions_after_fills', 'ledger_case'],
                       np=np, pd=harness.pd, D=Decimal, EPS=1e-8, ORIGIN=origin, replay=replay,
                       METHODS=('equal', 'cash', 'markowitz', 'kelly'), ledger_hash=hashes.ledger_hash,
                       patch=patch, defaultdict=defaultdict)
    wide = load_module('tools/s09/m03_wide_development.py', repo,
                       ['active_independent_assess'], np=np, gate=gate)
    gate.independent_assess = wide.active_independent_assess
    config = parse('research/studies/path_allocation/protocol.json', repo)
    rule = parse('research/stages/s06/scenarios/protocol.json', repo)
    gate_plan = parse('research/completion/wide_2020_risk_gate_protocol.json', repo)
    return gate, config, rule, gate_plan
