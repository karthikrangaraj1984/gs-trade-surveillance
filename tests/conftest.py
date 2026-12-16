import os
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["SURV_DB"] = str(Path(tempfile.mkdtemp()) / "test.sqlite")


@pytest.fixture()
def conn(tmp_path):
    from surv import cases
    c = cases.connect(tmp_path / "cases.sqlite")
    yield c
    c.close()
