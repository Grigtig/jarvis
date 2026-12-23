import gc
import os
import sys
import tempfile
from pathlib import Path

import pytest

os.environ["APPDATA"] = tempfile.mkdtemp()  # never touch the real JARVIS settings
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


@pytest.fixture(autouse=True)
def tidy_windows_on_the_main_thread():
    """Python may free a closed test window on any thread, and Tk then hangs. Real JARVIS opens only one."""
    gc.disable()
    yield
    gc.collect()
