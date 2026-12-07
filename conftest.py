"""pytest 共享夹具：每个用例使用独立的临时 SQLite 库。"""
import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("HARNESS_DB_PATH", str(tmp_path / "test.db"))
    with TestClient(app) as c:
        yield c
