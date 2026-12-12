"""Восстановление слоев движка и побайтный повтор принятого P23."""

import importlib
import json
import os
import platform
import subprocess
import sys
from argparse import ArgumentParser
from hashlib import file_digest
from importlib.metadata import version
from pathlib import Path
from shutil import copyfileobj

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[4]
P23 = "research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay.exact_transfer"


def checksum(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def manifest():
    return json.loads((HERE / "manifest.json").read_bytes())


def roots(pins, *, overlay_required):
    engine = Path.cwd()
    if engine.name != f"vkr-portfolio-research-{pins['revisions']['engine']}":
        raise ValueError(f"Неверный каталог снимка движка {engine}")
    result = {"REPO": REPO, "ENGINE": engine}
    if overlay_required:
        result["OVERLAY"] = Path(os.environ["OVERLAY"]).resolve(strict=True)
    return result


def locate(path, folders):
    root, _, relative = path.partition("/")
    return folders[root.removeprefix("$")] / relative


def restore_engine_layers(pins):
    folders = roots(pins, overlay_required=False)
    for path in pins["engine_layers_from_research"]:
        target = locate(path, folders)
        relative = target.relative_to(folders["ENGINE"])
        source = REPO / relative
        expected = pins["inputs_sha256"][path]
        if checksum(source) != expected:
            raise ValueError(f"Не совпадает слой М05 {source}")
        if target.exists():
            if checksum(target) != expected:
                raise ValueError(f"Конфликт с существующим слоем {target}")
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as stream, source.open("rb") as body:
            copyfileobj(body, stream)


def check_inputs():
    import numpy as np
    import scipy

    pins = manifest()
    folders = roots(pins, overlay_required=True)
    runtime = pins["runtime"]
    if (platform.python_version(), platform.system(), platform.machine()) != (
        runtime["python"],
        runtime["system"],
        runtime["machine"],
    ):
        raise ValueError("Разошлись Python, ОС или архитектура среды P23")
    for package, expected in runtime["packages"].items():
        if version(package) != expected:
            raise ValueError(f"Не совпала версия {package}, ожидается {expected}")
    for module, expected in (
        (np, runtime["numpy_blas"]),
        (scipy, runtime["scipy_blas"]),
    ):
        actual = module.show_config(mode="dicts")["Build Dependencies"]["blas"]["name"]
        if actual != expected:
            raise ValueError(
                f"{module.__name__}: ожидался BLAS {expected}, получен {actual}"
            )
    for path, digest in pins["inputs_sha256"].items():
        actual = checksum(locate(path, folders))
        if actual != digest:
            raise ValueError(f"Не совпал SHA-256 {path}: {actual}, ожидается {digest}")
    for name in pins["verify_imports"]:
        expected = pins["imports"][name]["path"]
        actual = Path(importlib.import_module(name).__file__).resolve()
        if actual != locate(expected, folders).resolve():
            raise ValueError(f"Подменен импорт {name}: {actual}, ожидается {expected}")
    return pins


def main():
    parser = ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--restore-engine-layers", action="store_true")
    mode.add_argument("--check-inputs", action="store_true")
    args = parser.parse_args()
    if args.restore_engine_layers:
        restore_engine_layers(manifest())
        print("Слои М05 сверены")
        return
    pins = check_inputs()
    print("Версии, импорты и входы P23 сверены", flush=True)
    if args.check_inputs:
        return
    engine = (sys.executable, "-B", "-m")
    for module, *flags in (
        (P23 + ".run", "--preflight"),
        (P23 + ".run", "--check"),
        (
            P23 + ".verify_independent",
            "--check",
            "--result-sha256",
            pins["p23_receipts"]["result_sha256"],
        ),
    ):
        subprocess.run((*engine, module, *flags), check=True)


if __name__ == "__main__":
    main()
