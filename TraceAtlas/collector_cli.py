"""Run bundled collector commands without pip install."""
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent / "collector"))
from traceatlas.__main__ import main
if __name__ == "__main__":
    raise SystemExit(main())
