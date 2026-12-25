"""Локальная сверка требований R25, отдельно от воспроизводимой сборки"""
import importlib.metadata
import json
from pathlib import Path
import platform
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from research.hq_reviews.r34.results.astra.pins import ROOT, HQ, digest, read


def inspect():
    expected = json.loads(read(ROOT, HQ / "r25/environment.json"))
    observed = dict(implementation=platform.python_implementation(), python=platform.python_version(),
                    os=platform.mac_ver()[0], arch=platform.machine())
    for name in ("numpy", "scipy"):
        try:
            observed[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            observed[name] = "NOT_FOUND"
    mismatch = [k for k,v in observed.items() if v != expected[k]]
    binary = digest(Path(sys.executable).read_bytes())
    if binary != expected["binaries"]["python"]:
        mismatch.append("python_binary")
    # Метаданных пакетов недостаточно для подтверждения бинарных модулей и числа потоков
    return dict(observed=observed, python_sha256=binary, mismatch=mismatch,
                status="STOP" if mismatch else "UNKNOWN", authorization="NOT_GRANTED")


if __name__ == "__main__":
    print(json.dumps(inspect(), sort_keys=True))
