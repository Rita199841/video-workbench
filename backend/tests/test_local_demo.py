import json
import os
import secrets
import subprocess

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import local_demo as demo
from app.auth import make_user, transaction
from app.core.config import Settings
from app.main import app

PATH = "/api/v1/demo/enter"
HEADERS = {"Origin": demo.WEB, "Sec-Fetch-Site": "same-site"}


@pytest.fixture
def local(monkeypatch, tmp_path):
    settings = Settings(
        _env_file=None, postgres_port=55433, postgres_db="sunsort", web_origin=demo.WEB
    )
    monkeypatch.setattr(demo, "get_settings", lambda: settings)
    monkeypatch.setattr(demo.sys, "platform", "darwin")
    monkeypatch.setenv("SUNSORT_LOCAL_ENTRY", "1")
    monkeypatch.delenv("SUNSORT_SWANYO_ENTRY", raising=False)
    monkeypatch.setenv("SWANYO_API_KEY_FILE", "")
    monkeypatch.setenv("SWANYO_API_KEY", "")
    monkeypatch.setenv("SUNSORT_ACCOUNTS_FILE", str(tmp_path / "accounts.json"))
    return settings


def test_explicit_demo_only(local, monkeypatch):
    with TestClient(app) as client:
        assert client.post(PATH, json={"role": "admin"}, headers=HEADERS).status_code == 404
    assert PATH not in app.openapi()["paths"]
    assert demo.enabled()
    monkeypatch.delenv("SUNSORT_LOCAL_ENTRY")
    with pytest.raises(SystemExit):
        demo.main()
    monkeypatch.setenv("SUNSORT_LOCAL_ENTRY", "1")
    monkeypatch.setenv("SWANYO_API_KEY_FILE", "unused")
    assert not demo.enabled()
    monkeypatch.setenv("SUNSORT_SWANYO_ENTRY", "1")
    assert demo.enabled()
    monkeypatch.setenv("SWANYO_API_KEY", secrets.token_hex(12))
    assert not demo.enabled()
    monkeypatch.delenv("SWANYO_API_KEY")
    for values in (
        {"postgres_db": "other"},
        {"postgres_host": "example.invalid"},
        {"postgres_port": 5432},
        {"web_origin": "http://localhost:3010"},
        {"draftpilot_devices_json": "[{}]"},
        {"draftpilot_probe_slots_json": "[{}]"},
    ):
        config = Settings(_env_file=None, **(local.model_dump() | values))
        monkeypatch.setattr(demo, "get_settings", lambda config=config: config)
        assert not demo.enabled()


def test_browser_socket_owner(monkeypatch):
    def simulated(args, **opts):
        assert str(os.getuid()) in args
        return subprocess.CompletedProcess(args, 0, stdout="n127.0.0.1:5050->127.0.0.1:8010\n")

    monkeypatch.setattr(demo.subprocess, "run", simulated)
    assert demo.same_local_user(5050)
    assert not demo.same_local_user(5051)

    def fail(*args, **kwargs):
        raise subprocess.TimeoutExpired("lsof", 3)

    monkeypatch.setattr(demo.subprocess, "run", fail)
    assert not demo.same_local_user(5050)


def test_demo_sign_in(workspace, local, monkeypatch, tmp_path):
    client, _, _, _, _, session = workspace
    api = FastAPI()
    api.include_router(demo.router)
    api.dependency_overrides[transaction] = app.dependency_overrides[transaction]
    monkeypatch.setattr(demo, "same_local_user", lambda port: port == 5050)

    def enter(*, role="admin", headers=HEADERS, host="127.0.0.1", port=5050):
        with TestClient(api, base_url="http://" + demo.HOST, client=(host, port)) as browser:
            return browser.post(PATH, json={"role": role}, headers=headers)

    assert enter(headers={}).status_code == 403
    assert enter(headers=HEADERS | {"Origin": "http://example.invalid"}).status_code == 403
    assert enter(headers=HEADERS | {"Host": "example.invalid"}).status_code == 403
    assert enter(headers=HEADERS | {"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert enter(port=5051).status_code == 403
    assert enter(host="192.0.2.1").status_code == 403
    assert enter(role="other").status_code == 422
    assert enter().status_code == 503
    accounts = {name: secrets.token_urlsafe(20) for name in ("demo_admin", "demo_viewer")}
    with session() as db, db.begin():
        for name, pw in accounts.items():
            db.add(make_user(name, pw))
    f = tmp_path / "accounts.json"
    f.write_text(json.dumps(accounts))
    f.chmod(0o644)
    assert enter().status_code == 503
    f.chmod(0o600)
    for role in ("admin", "viewer"):
        response = enter(role=role)
        assert response.status_code == 200 and response.headers["Cache-Control"] == "no-store"
        assert all(password not in response.text for password in accounts.values())
        auth = {"Authorization": "Bearer " + response.json()["access_token"]}
        assert client.get("auth/me", headers=auth).json()["username"] == "demo_" + role
        assert client.post("auth/logout", headers=auth).is_success
        assert client.get("auth/me", headers=auth).status_code == 401
    link = tmp_path / "link"
    link.symlink_to(f)
    monkeypatch.setenv("SUNSORT_ACCOUNTS_FILE", str(link))
    assert enter().status_code == 503
