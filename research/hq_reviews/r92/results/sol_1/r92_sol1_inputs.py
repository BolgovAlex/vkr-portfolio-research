"""Локальная загрузка закрепленного кода R92 Sol 1"""

from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[5]
REVIEW_DIR = Path("research/hq_reviews")
ROUND = REVIEW_DIR / "r92"
REVISION = "45da48ac303cf52d4e5d027746779ead123d7046"
MANIFEST = ROUND / "sol_1.sha256"
MANIFEST_HASH = "412665c6813a665bd187e6bad807f3fa6da75f4d50465764d39738464ea7bd14"


def pinned_bytes(root: Path, relative: Path, expected: str) -> bytes:
    try:
        raw = (root / relative).read_bytes()
    except OSError as error:
        raise ImportError(f"закрепленный файл недоступен - {relative}") from error
    if sha256(raw).hexdigest() != expected:
        raise ImportError(f"не совпал SHA-256 - {relative}")
    return raw


def load_pinned(relative: Path, expected: str):
    pinned_bytes(ROOT, relative, expected)
    path = ROOT / relative
    name = "_r92_sol1_" + path.stem + "_" + sha256(str(path).encode()).hexdigest()[:12]
    spec = spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"не удалось загрузить {relative}")
    module = module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        sys.modules.pop(name, None)
        raise
    return module
