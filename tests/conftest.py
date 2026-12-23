import os
import sys
import tempfile
from pathlib import Path

os.environ["APPDATA"] = tempfile.mkdtemp()  # never touch the real JARVIS settings
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
