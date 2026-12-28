"""Enable these isolated backend tests when collected from the repository root."""
import sys
from pathlib import Path

backend = str(Path(__file__).resolve().parents[1])
if backend not in sys.path:
    sys.path.insert(0,backend)
