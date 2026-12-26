"""Administrator entry: python cli/emt.py <command-group> ...  (harnesses use their own stage launcher)."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(1, str(Path(__file__).resolve().parents[1]))  # harness_gen

from emt.main import main

if __name__ == "__main__":
    raise SystemExit(main())
