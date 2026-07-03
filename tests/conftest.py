import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import create_app  # noqa: E402


@pytest.fixture()
def app(tmp_path):
    """App with a throwaway database, no demo seed, rate limiting off."""
    return create_app({
        "DATABASE_PATH": str(tmp_path / "test.db"),
        "SEED_DEMO_DATA": False,
        "RATELIMIT_ENABLED": False,
        "TESTING": True,
    })


@pytest.fixture()
def client(app):
    return app.test_client()
