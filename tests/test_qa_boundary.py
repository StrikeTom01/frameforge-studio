"""These tests intentionally live OUTSIDE backend/tests to guard collection isolation."""
from pathlib import Path

from backend.app.main import DATA_DIR, DB
from tools.offline_qa import _storage


def test_root_collection_isolates_before_app_import():
    assert DATA_DIR.resolve() == Path(_storage.name).resolve()
    assert Path(DB).resolve().parent == DATA_DIR.resolve()
    assert DATA_DIR.resolve() != (Path(__file__).resolve().parents[1] / 'data').resolve()


def test_importing_nested_fixture_does_not_switch_database():
    import os
    from backend.tests import conftest  # noqa: F401
    assert Path(os.environ['FRAMEFORGE_DATA']).resolve() == DATA_DIR.resolve()
