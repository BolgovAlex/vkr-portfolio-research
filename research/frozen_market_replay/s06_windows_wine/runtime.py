"""Record the actual runtime of the Windows S06 generators."""

import ctypes
import json
from pathlib import Path
import sys
import sysconfig
import zlib

import numpy
import pandas
import pyarrow


def main():
    platform = sysconfig.get_platform()
    if platform != "win-amd64":
        raise SystemExit(f"expected Windows AMD64, got {platform}")
    library = Path(numpy.__file__).parent.parent / "numpy.libs"
    openblas = ctypes.CDLL(str(next(library.glob("libscipy_openblas*.dll"))))
    get_config = openblas.scipy_openblas_get_config64_
    get_corename = openblas.scipy_openblas_get_corename64_
    get_config.restype = get_corename.restype = ctypes.c_char_p
    print(json.dumps({
        "python": sys.version, "platform": platform, "zlib": zlib.ZLIB_RUNTIME_VERSION,
        "numpy": numpy.__version__, "pandas": pandas.__version__, "pyarrow": pyarrow.__version__,
        "openblas_config": get_config().decode(), "openblas_core": get_corename().decode(),
        "numpy_enabled_cpu_features": [
            feature for feature, enabled in numpy._core._multiarray_umath.__cpu_features__.items() if enabled
        ],
    }))


if __name__ == "__main__":
    main()
