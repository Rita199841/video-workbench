"""Synthetic bytes and the offline DraftPilot v0.4 table contract only."""

import csv
import json
from hashlib import sha256
from io import BytesIO
from unittest.mock import Mock
from uuid import uuid4
from zipfile import ZipFile

import pytest
from fastapi import HTTPException
from sqlalchemy.orm import Session

from app import publish_media
from app.integrations import publish_pack
from app.integrations.storage import LocalStorage
from app.models import PublishPlan, RenderRun, TitleCandidate, TrackAMix

TITLE = '“Desk, lamp” or "bedside"? 看看这盏灯 💡'
TAGS = ["#Desk", "#夜读", "#lamp_1"]
TEXT = TITLE + "\n\n#Desk #夜读 #lamp_1"
VIDEO = b"\x00\x00\x00\x18ftyp" + bytes(1016)


def _pack(batch, rows, videos):
    store = Mock()
    store.open.side_effect = [BytesIO(v) for v in videos]
    output = BytesIO()
    publish_pack.pack(batch, rows, store, output)
    return output.getvalue()


def row(video=VIDEO):
    return {
        "attempt_id": str(uuid4()),
        "plan_id": str(uuid4()),
        "version": 3,
        "output_version_id": str(uuid4()),
        "candidate_id": str(uuid4()),
        "title": TITLE,
        "hashtags": TAGS,
        "caption_sha256": sha256(TEXT.encode()).hexdigest(),
        "video_sha256": sha256(video).hexdigest(),
        "video_size": len(video),
        "account": "private-account",
        "scheduled_at": "2040-01-02T12:00:00Z",
        "storage_key": "/private/example",
        "product_link": "https://example.invalid",
    }


def test_pack_replays_exact_bytes_and_roundtrips_the_approved_caption():
    batch = uuid4()
    videos = [VIDEO, VIDEO + b"2"]
    rows = [row(video) for video in videos]
    assert publish_pack.caption(TITLE, TAGS) == TEXT
    data = _pack(batch, rows, videos)
    assert data == _pack(batch, rows, videos)
    with ZipFile(BytesIO(data)) as archive:
        raw = archive.read("DraftPilot.csv")
        assert raw.startswith(b"\xef\xbb\xbf")
        # The partner reader uses splitlines(), strips cells and numbers nonempty
        # rows starting at one. Commas and double quotes must survive that parser.
        header, *jobs = csv.reader(raw.decode("utf-8-sig").splitlines(), strict=True)
        assert header == ["视频路径", "标题", "标签", "备注"]
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["batch_id"] == str(batch) and manifest["schema"] == "publish-pack/v1"
        assert len(archive.namelist()) == 4
        for index, (job, record, source, video) in enumerate(
            zip(jobs, manifest["rows"], rows, videos, strict=True), 1
        ):
            attempt = source["attempt_id"]
            path = f"videos/{attempt}.mp4"
            assert job == [path, TITLE, " ".join(TAGS), f"attempt_id={attempt}"]
            assert archive.read(path) == video
            assert record == {
                **{
                    k: source[k]
                    for k in (
                        "attempt_id",
                        "plan_id",
                        "candidate_id",
                        "output_version_id",
                        "version",
                        "video_sha256",
                        "caption_sha256",
                    )
                },
                "row": index,
                "video_path": path,
            }
            for key in ("account", "scheduled_at", "storage_key", "product_link"):
                assert source[key].encode() not in raw + archive.read("manifest.json")


@pytest.mark.parametrize(
    "title",
    [
        " leading",
        "trailing ",
        "+SUM(1)",
        "\uff1dSUM(1)",
        "-1",
        "@tag",
        "\ufeff=1",
        "\u200b=1",
        "\u200d=1",
        "line\nbreak",
        "bad\rvalue",
        "line\u2028break",
        "x\tvalue",
        "e\u0301",
        "x #lamp",
        "/tmp/example.mp4",
        "secret token=sample",
    ],
)
def test_invalid_or_mutating_caption_is_rejected(title):
    with pytest.raises(HTTPException) as error:
        publish_pack.caption(title, TAGS)
    assert error.value.status_code == 422


@pytest.mark.parametrize(
    "tags",
    [TAGS[:2], [*TAGS, "#DESK"], [*TAGS, "#\uff24esk"], [*TAGS, "#a,b"], [*TAGS, "bad"]],
)
def test_tag_count_normalization_and_separators(tags):
    with pytest.raises(HTTPException) as error:
        publish_pack.caption(TITLE, tags)
    assert error.value.status_code == 422


def test_pack_fails_closed_on_mismatches_or_excess_size(monkeypatch):
    first = row()
    for changes, status in [
        ({"attempt_id": "../outside"}, 422),
        ({"attempt_id": first["attempt_id"]}, 422),
        ({"version": False}, 422),
        ({"title": "Different copy"}, 409),
        ({"hashtags": TAGS[::-1]}, 409),
        ({"video_sha256": "0" * 64}, 409),
    ]:
        with pytest.raises(HTTPException) as error:
            _pack(uuid4(), [first, {**row(), **changes}], [VIDEO, VIDEO])
        assert error.value.status_code == status
    for videos in ([VIDEO + b"x"], [bytes(1024)], [VIDEO[:1023]]):
        with pytest.raises(HTTPException):
            _pack(uuid4(), [first], videos)
    monkeypatch.setattr(publish_pack.get_settings(), "max_mix_output_mb", 1)
    with pytest.raises(HTTPException) as error:
        _pack(uuid4(), [{**first, "video_size": 2**20 + 1}], [VIDEO])
    assert error.value.status_code == 413


@pytest.mark.parametrize("line", ["A", "B"])
def test_media_uses_the_reviewed_output_and_revalidates_bytes(tmp_path, line):
    project, output, task, root = uuid4(), uuid4(), uuid4(), uuid4()
    candidate = TitleCandidate(project_id=project, output_version_id=output)
    meta = {"size": len(VIDEO), "sha256": sha256(VIDEO).hexdigest()}
    shared = dict(
        project_id=project,
        output_version_id=output,
        status="waiting_review",
        review_decision="approved",
        id=task,
    )
    records = {}
    if line == "A":
        candidate.mix_id = task
        delivery = TrackAMix(
            **shared, selected=True, mp4_size=len(VIDEO), mp4_sha256=meta["sha256"]
        )
        key = f"projects/{project}/track-a/{output}/preview.mp4"
    else:
        candidate.render_id = task
        delivery = RenderRun(**shared, root_delivery_task_id=root, artifacts={"video": meta})
        records[RenderRun, root] = RenderRun(
            id=root, project_id=project, selected_output_version_id=output
        )
        key = f"projects/{project}/deliveries/{output}/final.mp4"
    records[type(delivery), task] = delivery
    db = Mock(spec=Session)
    db.get.side_effect = lambda table, ident: records.get((table, ident))
    store = LocalStorage(tmp_path)
    assert publish_media.metadata(db, project, candidate) == meta
    plan = PublishPlan(
        project_id=project,
        output_version_id=output,
        video_storage_key=publish_media.storage_key(project, output, line),
        snapshot={"line": line, "video_size": meta["size"], "video_sha256": meta["sha256"]},
    )
    assert plan.video_storage_key == key
    for broken in (None, VIDEO[:-1], VIDEO + b"x", b"x" * len(VIDEO)):
        if broken:
            store.put(key, BytesIO(broken))
        with pytest.raises(HTTPException) as error:
            publish_media.read_video(store, plan)
        assert error.value.status_code == 409
    store.put(key, BytesIO(VIDEO))
    stream = BytesIO()
    publish_media.read_video(store, plan, stream)
    assert stream.getvalue() == VIDEO
    with pytest.raises(HTTPException) as error:
        publish_media.metadata(db, uuid4(), candidate)
    assert error.value.status_code == 404
    candidate.output_version_id = uuid4()
    with pytest.raises(HTTPException):
        publish_media.metadata(db, project, candidate)
    candidate.output_version_id = output
    if line == "A":
        delivery.selected = False
    else:
        records[RenderRun, root].selected_output_version_id = uuid4()
    # New plans require today's selection. Frozen plans keep their original file.
    with pytest.raises(HTTPException):
        publish_media.metadata(db, project, candidate)
    stream = BytesIO()
    publish_media.read_video(store, plan, stream)
    assert stream.getvalue() == VIDEO
    plan.output_version_id = uuid4()
    with pytest.raises(HTTPException):
        publish_media.read_video(store, plan)
