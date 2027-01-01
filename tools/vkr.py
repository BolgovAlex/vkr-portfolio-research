"""Учебный портфель TEST и разрешенные сводки США"""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "research" / "hq_reviews"))
from r200.acceptance.app import main

if __name__ == "__main__":
    sys.exit(main())
