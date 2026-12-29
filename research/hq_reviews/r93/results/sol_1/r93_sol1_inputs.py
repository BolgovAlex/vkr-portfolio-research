"""Загрузка закрепленных входов и кода R93 Sol 1"""

from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[5]
REVIEW = Path("research/hq_reviews")
ROUND = REVIEW / "r93"
REVISION = "e16f714971df067268e9d08d941ba39650f3692f"
MANIFEST = ROUND / "sol_1.sha256"
MANIFEST_SHA256 = "8088e8e66bbc606b5f6f2f313a3ca2bb5764888ed8b597c4b96cad8e9e0c13c1"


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
    name = f"_r93_sol1_{path.stem}_{sha256(str(path).encode()).hexdigest()[:12]}"
    spec = spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"не удалось загрузить {relative}")
    module = module_from_spec(spec)
    sys.modules[name] = module
    sys.path.insert(0, str(path.parent))
    try:
        spec.loader.exec_module(module)
    except Exception:
        sys.modules.pop(name, None)
        raise
    finally:
        sys.path.pop(0)
    return module
