import hashlib
import logging
import secrets
import shutil
import subprocess
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app import asset_access, assets, auth, media_folder
from app.core.config import get_settings
from app.integrations.media_signing import MediaSettings, RedactMediaQuery
from app.models import AssetVersion, AuditEvent, LoginSession, Member, User, now


@pytest.fixture(autouse=True)
def isolated_key(monkeypatch, tmp_path):
    monkeypatch.setitem(MediaSettings.model_config, "env_file", None)
    monkeypatch.delenv("TRACK_B_MEDIA_SIGNING_KEY", raising=False)
    monkeypatch.setenv("TRACK_B_MEDIA_SIGNING_KEY_FILE", str(tmp_path / "private" / "media.key"))


@pytest.fixture
def folder(monkeypatch, tmp_path):
    root = tmp_path / "files"
    monkeypatch.setitem(get_settings().__dict__, "storage_directory", root)
    media_folder.prepare("init")
    return root


@pytest.fixture
def movie(workspace, folder, tmp_path):
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("requires FFmpeg and FFprobe")
    client, owner, _, _, pid, _ = workspace
    path = tmp_path / "synthetic.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=blue:s=64x64:d=1",
            "-c:v",
            "mpeg4",
            str(path),
        ],
        check=True,
    )
    data = path.read_bytes()
    ticket = client.post(
        "uploads",
        headers=owner,
        json={
            "name": "demo.mp4",
            "project_id": pid,
            "size_bytes": len(data),
            "scope": "reference_only",
            "reference_url": "https://example.org/mock",
        },
    ).json()["id"]
    content = client.put(
        f"uploads/{ticket}/content",
        headers={**owner, "Content-Type": "video/mp4"},
        content=data,
    )
    assert content.status_code == 204
    upload = client.post(f"uploads/{ticket}/complete", headers=owner)
    assert upload.status_code == 200
    version = upload.json()["version_id"]
    return f"asset-versions/{version}", version, data


def preview(client, base, owner):
    response = client.get(base + "/access", headers=owner)
    assert response.status_code == 200
    assert "no-store" in response.headers["cache-control"]
    url = response.json()["url"]
    assert url.startswith("/api/v1/" + base + "/media?")
    return "http://testserver" + url


def test_folder_init_is_private_and_repeatable(folder, monkeypatch):
    path = MediaSettings().key_path
    assert path.stat().st_mode & 0o777 == 0o600
    assert folder.stat().st_mode & 0o777 == 0o700
    key = MediaSettings().signing_key()
    assert key
    (folder / "sentinel").write_bytes(b"keep")
    media_folder.prepare("init")
    media_folder.prepare("check")
    assert list(folder.iterdir()) == [folder / "sentinel"]
    assert (folder / "sentinel").read_bytes() == b"keep"
    assert key == MediaSettings().signing_key()
    monkeypatch.setenv("TRACK_B_MEDIA_SIGNING_KEY_FILE", str(folder / "bad.key"))
    with pytest.raises(ValueError):
        media_folder.prepare("init")
    assert not (folder / "bad.key").exists()


def test_signed_preview_range_integrity_and_privacy(workspace, movie):
    client, owner, guest, _, _, session = workspace
    base, version, data = movie
    assert client.get(base + "/access").status_code == 401
    assert client.get(base + "/access", headers=guest).status_code == 404
    url = preview(client, base, owner)
    assert client.get(url).content == data
    head = client.head(url)
    assert head.status_code == 200 and head.content == b""
    assert head.headers["content-length"] == str(len(data))
    assert head.headers["referrer-policy"] == "no-referrer"
    assert "no-store" in head.headers["cache-control"]
    for source, expected in [
        ("0-4", data[:5]),
        ("2-", data[2:]),
        ("-10", data[-10:]),
        ("3-99999", data[3:]),
    ]:
        part = client.get(url, headers={"Range": "bytes=" + source})
        assert part.status_code == 206 and part.content == expected
        assert part.headers["content-range"].endswith(f"/{len(data)}")
    assert client.get(url, headers={"Range": f"bytes={len(data)}-"}).status_code == 416
    access = client.get(base + "/access", headers=owner).json()
    assert access["expires_in"] == 300 and access["size_bytes"] == len(data)
    assert access["sha256"] == hashlib.sha256(data).hexdigest()
    with session() as db:
        row = db.scalar(select(AuditEvent).where(AuditEvent.action == "asset.preview_signed"))
        assert row.target_id == UUID(version) and row.details == {"expires_in": 300}


def test_invalid_preview_cannot_read_storage(workspace, movie, monkeypatch):
    client, owner, _, _, _, _ = workspace
    base, version, _ = movie
    url = preview(client, base, owner)
    query = parse_qs(urlsplit(url).query)
    with monkeypatch.context() as guard:

        def no_open(*args):
            pytest.fail("unverified signature reached storage")

        guard.setattr(assets.LocalStorage, "open", no_open)
        for altered in [
            url.split("?")[0],
            url + "&sig=bad",
            url.replace(version, str(uuid4())),
            url.replace(query["uid"][0], uuid4().hex),
            url.replace(query["exp"][0], str(int(query["exp"][0]) - 1)),
            url.replace(query["sig"][0], "0" * 64),
            url + "0",
        ]:
            assert client.get(altered).status_code == 404
        guard.setattr(asset_access, "now", lambda: now() + timedelta(seconds=301))
        assert client.head(url).status_code == 404
    monkeypatch.setenv("TRACK_B_MEDIA_SIGNING_KEY", secrets.token_hex(32))
    assert client.get(url).status_code == 404
    assert client.get(preview(client, base, owner)).status_code == 200


def test_membership_session_and_logout_revoke_access(workspace, movie):
    client, owner, guest, name, pid, session = workspace
    base, _, _ = movie
    client.put(f"projects/{pid}/members", headers=owner, json={"username": name, "role": "member"})
    member_url = preview(client, base, guest)
    assert client.get(member_url).status_code == 200
    with session() as db, db.begin():
        member = db.scalar(select(User).where(User.username == name))
        db.delete(db.get_one(Member, (UUID(pid), member.id)))
    assert client.get(member_url).status_code == 404
    with session() as db, db.begin():
        user = db.scalar(
            select(User)
            .where(User.username != name)
            .join(Member)
            .where(Member.project_id == UUID(pid))
        )
        db.scalar(select(LoginSession).where(LoginSession.user_id == user.id)).expires_at = (
            now() + timedelta(seconds=60)
        )
    assert 0 < client.get(base + "/access", headers=owner).json()["expires_in"] <= 60
    url = preview(client, base, owner)
    assert client.post("auth/logout", headers=owner).status_code == 204
    assert client.get(url).status_code == 404


def test_missing_key_legacy_and_invalid_key_fail_closed(workspace, movie):
    client, owner, _, _, _, _ = workspace
    base, _, data = movie
    url = preview(client, base, owner)
    path = MediaSettings().key_path
    path.unlink()
    access = client.get(base + "/access", headers=owner).json()
    assert access["url"] is None and access["expires_in"] == 0
    assert client.get(url).status_code == 404
    assert client.get(base + "/content", headers=owner).content == data
    path.write_text("invalid")
    with pytest.raises(ValueError):
        media_folder.prepare("init")
    assert path.read_text() == "invalid"
    assert client.get(base + "/access", headers=owner).status_code == 503
    path.write_text(secrets.token_hex(32))
    path.chmod(0o644)
    assert client.get(base + "/access", headers=owner).status_code == 503


def test_tampered_file_and_symlink_are_never_served(workspace, movie, folder):
    client, owner, _, _, _, session = workspace
    base, version, data = movie
    url = preview(client, base, owner)
    with session() as db:
        path = folder / db.get_one(AssetVersion, UUID(version)).storage_key
    path.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
    assert client.get(url, headers={"Range": "bytes=0-2"}).status_code == 404
    assert client.get(base + "/content", headers=owner).status_code == 404
    path.unlink()
    assert client.head(url).status_code == 404
    other = folder / "another.mp4"
    other.write_bytes(data)
    path.symlink_to(other)
    assert client.get(url).status_code == 404
    assert client.get(base + "/content", headers=owner).status_code == 404


def test_uvicorn_redacts_signed_access_including_redirects():
    for path in ["/api/v1/asset-versions/x/media", "/api/v1/asset-versions/x/media/"]:
        args = ("client", "GET", path + "?sig=secret", "1.1", 200)
        record = logging.LogRecord("uvicorn.access", 20, "", 1, "%s %s %s %s %s", args, None)
        assert RedactMediaQuery().filter(record)
        assert "secret" not in record.getMessage() and path in record.getMessage()


def test_disabled_account_and_distinct_sessions(workspace, movie):
    client, owner, _, _, _, session = workspace
    base, _, _ = movie
    user_id = UUID(client.get("auth/me", headers=owner).json()["id"])
    url = preview(client, base, owner)
    with session() as db, db.begin():
        db.get_one(User, user_id).active = False
    assert client.get(url).status_code == 404
    assert client.get(base + "/access", headers=owner).status_code == 401
    with session() as db, db.begin():
        db.get_one(User, user_id).active = True
        db.add(
            LoginSession(
                digest=secrets.token_hex(32), user_id=user_id, expires_at=now() + timedelta(hours=1)
            )
        )
    assert client.post("auth/logout", headers=owner).status_code == 204
    assert client.get(url).status_code == 404


def test_bad_version_key_denied_for_signed_and_legacy(workspace, movie):
    client, owner, _, _, _, session = workspace
    base, version, _ = movie
    url = preview(client, base, owner)
    with session() as db, db.begin():
        db.get_one(AssetVersion, UUID(version)).storage_key = "staging/other/source.mp4"
    assert client.get(base + "/content", headers=owner).status_code == 404
    assert client.get(base + "/access", headers=owner).status_code == 404
    assert client.head(url).status_code == 404


def test_reject_writable_root_and_symlink_key(folder):
    folder.chmod(0o777)
    with pytest.raises(ValueError):
        media_folder.prepare("check")
    folder.chmod(0o700)
    path = MediaSettings().key_path
    path.symlink_to(path.rename(path.with_suffix(".bak")))
    with pytest.raises(ValueError):
        media_folder.prepare("init")


@pytest.mark.parametrize("disable", [False, True])
def test_revoke_every_session_and_preview_without_affecting_others(workspace, movie, disable):
    client, owner, guest, name, pid, session = workspace
    base, *_ = movie
    client.put(f"projects/{pid}/members", headers=owner, json={"username": name, "role": "member"})
    user_id = UUID(client.get("auth/me", headers=guest).json()["id"])
    token = secrets.token_urlsafe(32)
    second = {"Authorization": "Bearer " + token}
    password = secrets.token_urlsafe(18)
    with session() as db, db.begin():
        db.get_one(User, user_id).password_hash = auth.password_digest(
            password, secrets.token_hex(16)
        )
        db.add(
            LoginSession(
                digest=auth.token_digest(token),
                user_id=user_id,
                expires_at=now() + timedelta(hours=1),
            )
        )
    urls = [preview(client, base, credentials) for credentials in (guest, second)]
    owner_url = preview(client, base, owner)
    assert all(client.get(url).status_code == 200 for url in urls)
    with session() as db, db.begin():
        assert auth.revoke_sessions(db, name, disable=disable) == 2
        assert auth.revoke_sessions(db, name, disable=disable) == 0
        assert db.get_one(User, user_id).active is not disable
    for credentials in guest, second:
        assert client.get("auth/me", headers=credentials).status_code == 401
    assert client.get(owner_url).status_code == 200
    login = client.post("auth/login", json={"username": name, "password": password})
    assert login.status_code == (401 if disable else 200)
    assert all(client.get(url).status_code == 404 for url in urls)


def test_proxy_is_preview_only_and_bound_to_version(workspace, folder, movie):
    client, owner, _, _, _, session = workspace
    base, version, original = movie
    previous = preview(client, base, owner)
    proxy = b"synthetic-preview"
    with session() as db, db.begin():
        row = db.get_one(AssetVersion, UUID(version))
        key = assets.proxy_key(row)
        (folder / key).write_bytes(proxy)
        row.proxy_720 = meta = {
            "key": key,
            "size": len(proxy),
            "sha256": hashlib.sha256(proxy).hexdigest(),
        }
    assert client.get(previous).status_code == 404
    access = client.get(base + "/access", headers=owner).json()
    assert access["proxy"] and access["sha256"] == meta["sha256"]
    signed = preview(client, base, owner)
    assert client.get(signed).content == proxy
    assert client.get(base + "/content?preview=true", headers=owner).content == proxy
    assert client.get(base + "/content", headers=owner).content == original
    (folder / key).write_bytes(bytes(len(proxy)))
    assert client.get(signed).status_code == 404
    with session() as db, db.begin():
        row = db.get_one(AssetVersion, UUID(version))
        row.proxy_720 = {**meta, "key": f"projects/{uuid4()}/proxy-720p.mp4"}
    assert client.get(base + "/access", headers=owner).status_code == 404
    assert client.get(base + "/content", headers=owner).content == original
