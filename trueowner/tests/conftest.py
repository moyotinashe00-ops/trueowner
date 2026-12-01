import os
import tempfile

_tmp = tempfile.mkdtemp()
os.environ["TRUEOWNER_DB"] = f"sqlite:///{_tmp}/t.db"
os.environ["TRUEOWNER_DOCS"] = f"{_tmp}/docs"

import pytest
from fastapi.testclient import TestClient

from app.db import Base, SessionLocal, engine
from app.main import app
from app.seed import DEMO_PASSWORD, demo_transfer, seed


@pytest.fixture()
def client():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        seed(db)
        demo_transfer(db)
    return TestClient(app)


@pytest.fixture()
def login(client):
    def _login(nid):
        r = client.post("/api/auth/login", json={"national_id": nid, "password": DEMO_PASSWORD})
        assert r.status_code == 200, r.text
        return {"Authorization": f"Bearer {r.json()['token']}"}
    return _login
