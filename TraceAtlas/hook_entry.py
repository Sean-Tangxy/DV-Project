"""Stable absolute hook entry, without installing this collector globally."""
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent / "collector"))
from traceatlas.codex_hook import main
if __name__ == "__main__":
    main()
