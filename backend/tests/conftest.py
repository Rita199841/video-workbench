import os
import secrets

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.assets import storage
from app.auth import make_user, transaction
from app.core.config import get_settings
from app.core.database import Base, make_engine
from app.integrations.storage import LocalStorage
from app.main import app


@pytest.fixture
def workspace(tmp_path):
    if os.getenv("M1_TEST_POSTGRES") == "1":
        assert get_settings().postgres_db.endswith("_test")
        engine = make_engine()
    else:
        engine = create_engine(f"sqlite:///{tmp_path / 'test.sqlite'}")
        Base.metadata.create_all(engine)

    # One outer transaction per test. Exercise the migrated schema without keeping fixtures.
    with engine.connect() as connection:
        outer = connection.begin()

        def session():
            return Session(bind=connection, join_transaction_mode="create_savepoint")

        def override():
            with session() as db:
                yield db
                db.commit()

        app.dependency_overrides[transaction] = override
        app.dependency_overrides[storage] = lambda: LocalStorage(tmp_path / "files")
        try:
            with TestClient(app, base_url="http://testserver/api/v1/") as client:
                accounts = []
                for prefix in ("owner", "guest"):
                    username = prefix + secrets.token_hex(5)
                    password = secrets.token_urlsafe(24)
                    with session() as db, db.begin():
                        db.add(make_user(username, password))
                    r = client.post("auth/login", json={"username": username, "password": password})
                    assert r.status_code == 200
                    auth = {"Authorization": "Bearer " + r.json()["access_token"]}
                    assert client.get("auth/me", headers=auth).json()["username"] == username
                    accounts.append((username, auth))
                (_, owner), (guest_name, guest) = accounts
                r = client.post(
                    "projects",
                    headers=owner,
                    json={
                        "name": "示例",
                        "pack_config": {
                            "conflicting_terms": ["cup", "travelmug", "水杯", "随行杯"]
                        },
                        "product": "lamp",
                        "claims": ["便携"],
                        "forbidden": ["治近视"],
                    },
                )
                assert r.status_code == 201, r.text
                pid = r.json()["id"]
                yield client, owner, guest, guest_name, pid, session
        finally:
            app.dependency_overrides.clear()
            outer.rollback()
    engine.dispose()
