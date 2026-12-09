import pytest
from octopus_fixed import pipeline as fc


@pytest.fixture
def out(tmp_path):
    """Point the pipeline at an empty output folder for one test."""
    fc.configure(out_dir=tmp_path)
    return tmp_path
