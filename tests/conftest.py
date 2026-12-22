import os
import tempfile

# Set before any project import: importing monitoring.audit creates the database
os.environ["HOME"] = os.environ["USERPROFILE"] = tempfile.mkdtemp(prefix="crewctl-test-")
os.environ["CREWAI_DISABLE_TELEMETRY"] = "true"
os.environ["OTEL_SDK_DISABLED"] = "true"
os.environ.pop("REDIS_URL", None)

import pytest

from security import secrets


def no_redis(*args, **kwargs):
    raise ConnectionError("Redis is disabled in tests")


@pytest.fixture(autouse=True)
def workspace(tmp_path, monkeypatch):
    """Every test runs in an empty folder without credentials."""
    monkeypatch.chdir(tmp_path)
    for name in list(os.environ):
        if name.endswith(("_API_KEY", "_TOKEN", "_ENDPOINT", "_KEY")) or name == "DATABASE_URL":
            monkeypatch.delenv(name)
    # Never publish test events to a Redis that happens to run on this machine
    monkeypatch.setattr("redis.from_url", no_redis)
    secrets._secrets_cache.clear()
    secrets.configure_backend("env")
    yield tmp_path
    secrets._secrets_cache.clear()


@pytest.fixture
def policy(workspace):
    def write(text):
        (workspace / "rbac.yaml").write_text(text)
    write("roles:\n  tester:\n    allowed_tools: ['*']\n")
    return write
