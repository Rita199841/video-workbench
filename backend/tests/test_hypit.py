import json
import shutil
import subprocess
from uuid import uuid4
from zipfile import ZipFile

import pytest

from app.integrations import hypit


@pytest.mark.parametrize("missing", ("hypit-bin", "chrome-bin", "node", "ffmpeg", "ffprobe"))
def test_ready_requires_all_local_tools(monkeypatch, missing):
    monkeypatch.setenv("HYPIT_BIN", "hypit-bin")
    monkeypatch.setenv("HYPIT_CHROME", "chrome-bin")
    monkeypatch.setattr(hypit.shutil, "which", lambda name: name if name != missing else None)
    assert not hypit.ready()


@pytest.fixture
def local(monkeypatch, tmp_path):
    root = (tmp_path / "job").resolve()
    source = tmp_path / "private.mp4"
    source.write_bytes(b"video plus source audio")
    key = str(uuid4())
    shots = [
        {
            "mode": "real_clip",
            "asset_version_id": key,
            "duration_ms": ms,
            "subtitle": '<tag id="example"/>' + str(ms),
            "prompt": "private note",
        }
        for ms in (510, 510, 500)
    ]
    calls = []
    plan = {
        "ok": True,
        "targets": ["final.video"],
        "requestCount": 7,
        "providerRequestCount": 0,
        "localRequestCount": 7,
    }
    build = {"id": "local", "result": {"state": "complete"}, "work": {"outcome": "complete"}}
    streams = [
        {
            "codec_type": "video",
            "codec_name": "h264",
            "width": 720,
            "height": 1280,
            "avg_frame_rate": "30/1",
            "nb_frames": "46",
            "duration": "0.509000",
        }
    ]

    def run(args, *, cwd, env, timeout, check, capture_output, stdin):
        assert cwd == root and env["HOME"] == str(root)
        assert not {"SWANYO_API_KEY", "NODE_OPTIONS"} & env.keys()
        assert check and capture_output and stdin == subprocess.DEVNULL and timeout > 0
        data = {}
        if args[0] == "ffmpeg":
            if args[-1] == "-":
                assert "-xerror" in args and args[-2] == "null"
                calls.append("decode")
            elif args[-1].endswith(".mp4"):
                assert "-an" in args and args[args.index("-map") + 1] == "0:V:0"
                assert args[args.index("-protocol_whitelist") + 1] == "file"
                assert args[args.index("-map_metadata") + 1] == "-1"
                (root / args[-1]).write_bytes(b"silent")
            else:
                (root / args[-1]).write_bytes(b"caption")
        elif args[0] == "ffprobe":
            if args[-1] != "final.mp4":
                assert args[args.index("-select_streams") + 1] == "v:0"
                assert args[args.index("-show_entries") + 1] == "stream=duration"
                assert (root / args[-1]).read_bytes() == b"silent"
                calls.append("probe")
                return subprocess.CompletedProcess(args, 0, stdout=streams[0]["duration"].encode())
            data = {"streams": streams}
        else:
            assert args[0] == "hypit"
            calls.append(args[1])
            if args[1] == "plan":
                data = plan
            elif args[1] == "build":
                if build.get("timeout"):
                    raise subprocess.TimeoutExpired(args, timeout)
                data = {"build": build}
            elif args[1] == "get":
                assert args[2] == build["id"]
                (root / "render.mp4").write_bytes(b"rendered")
            elif args[1] == "runtime":
                assert args[2] == "down"
        return subprocess.CompletedProcess(args, 0, stdout=json.dumps(data).encode())

    monkeypatch.setenv("SWANYO_API_KEY", "example")
    monkeypatch.setenv("NODE_OPTIONS", "example")
    monkeypatch.setattr(hypit, "_tools", lambda: ("hypit", "chrome", "ffmpeg", "ffprobe"))
    monkeypatch.setattr(hypit, "gettempdir", lambda: str(tmp_path))
    monkeypatch.setattr(hypit.subprocess, "run", run)
    return (root, shots, {key: source}), calls, plan, build, streams


def test_local_render_and_portable_project(local):
    args, calls, *_ = local
    root, _, _ = args
    final, script = hypit.render(*args)
    assert calls == ["probe", "check", "plan", "build", "get", "runtime", "decode"]
    assert final.read_bytes() == b"silent"
    svml = script.read_text()
    assert "<tag" not in svml and svml.count("<asset:Video") == 1
    assert 'from="15f" until="31f"' in svml and 'from="31f" until="46f"' in svml
    profile = json.loads((root / "hypit.runtime.json").read_text())
    config = profile["endpoints"]["html.local"]["config"]
    assert profile["credentials"] == {}
    assert config["defaultConcurrency"] == config["workers"] == config["browserCapacity"] == 1
    assert json.loads((root / "delivery.json").read_text()) == {
        "local_requests": 7,
        "provider_requests": 0,
        "frame_count": 46,
    }
    with ZipFile(root / "project.zip") as bundle:
        assert set(bundle.namelist()) == {
            "main.svml",
            "main.svrun",
            "look.svs",
            "package.json",
            "shots.json",
            "assets/video-0.mp4",
            "assets/title-0.png",
            "assets/title-1.png",
            "assets/title-2.png",
        }
        assert bundle.read("assets/video-0.mp4") == b"silent"
        for name in bundle.namelist():
            assert str(root.parent).encode() not in bundle.read(name)
            assert b"private note" not in bundle.read(name)


@pytest.mark.parametrize(
    "change",
    [
        {"providerRequestCount": 1},
        {"requestCount": 8},
        {"targets": ["other"]},
        {"ok": False},
    ],
)
def test_reject_unexpected_execution_plan(local, change):
    args, calls, plan, *_ = local
    plan.update(change)
    with pytest.raises(RuntimeError, match="计划"):
        hypit.render(*args)
    assert calls == ["probe", "check", "plan"]
    assert not (args[0] / "delivery.json").exists()


@pytest.mark.parametrize("timeout", [True, False])
def test_stop_runtime_on_incomplete_build(local, timeout):
    args, calls, _, build, _ = local
    build.update(timeout=timeout, work={"outcome": "failed"})
    with pytest.raises(subprocess.TimeoutExpired if timeout else RuntimeError):
        hypit.render(*args)
    assert calls == ["probe", "check", "plan", "build", "runtime"]
    assert not (args[0] / "delivery.json").exists()


@pytest.mark.parametrize("bad", ["audio", "nb_frames", "avg_frame_rate"])
def test_reject_bad_media_before_delivery(local, bad):
    args, _, _, _, streams = local
    if bad == "audio":
        streams.append({"codec_type": "audio"})
    else:
        streams[0][bad] = "0"
    with pytest.raises(RuntimeError, match="规格"):
        hypit.render(*args)
    assert not (args[0] / "project.zip").exists()


@pytest.mark.parametrize("bad", ["missing", "link", "mode", "duration", "dirty"])
def test_reject_invalid_inputs_before_render(local, bad):
    args, calls, *_ = local
    root, shots, clips = args
    key = shots[0]["asset_version_id"]
    if bad == "missing":
        clips.clear()
    elif bad == "link":
        link = root.parent / "link.mp4"
        link.symlink_to(clips[key])
        clips[key] = link
    elif bad == "mode":
        shots[0]["mode"] = "swap_object"
    elif bad == "duration":
        shots[0]["duration_ms"] = 499
    else:
        root.mkdir()
        (root / "previous").touch()
    with pytest.raises(ValueError):
        hypit.render(*args)
    assert not calls


@pytest.mark.parametrize("duration", ["", "N/A", "NaN", "0.508999"])
def test_reject_unknown_or_short_video_for_longest_use(local, duration):
    args, calls, _, _, streams = local
    streams[0]["duration"] = duration
    args[1][0]["duration_ms"] = 500  # The later 510 ms shot reuses this source.
    with pytest.raises(ValueError, match="画面时长"):
        hypit.render(*args)
    assert calls == ["probe"]


@pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="Requires FFmpeg and FFprobe"
)
def test_long_audio_cannot_cover_short_picture(tmp_path, monkeypatch):
    source = tmp_path / "unequal.mp4"
    hypit._run(
        tmp_path,
        "ffmpeg",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        "color=blue:size=64x64:rate=30:duration=1",
        "-f",
        "lavfi",
        "-i",
        "sine=duration=2",
        "-c:v",
        "mpeg4",
        "-c:a",
        "aac",
        source.name,
    )
    probe = hypit._run(
        tmp_path,
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "stream=codec_type,duration",
        "-of",
        "json",
        source.name,
    )
    durations = {s["codec_type"]: float(s["duration"]) for s in json.loads(probe)["streams"]}
    assert durations["video"] == 1 and durations["audio"] > 1.5
    monkeypatch.setattr(hypit, "_tools", lambda: ("unused", "unused", "ffmpeg", "ffprobe"))
    monkeypatch.setattr(hypit, "gettempdir", lambda: str(tmp_path))
    monkeypatch.setattr(hypit, "_build", lambda *_: pytest.fail("Must reject before build"))
    key = str(uuid4())
    shots = [
        {"mode": "real_clip", "asset_version_id": key, "duration_ms": ms, "subtitle": "Demo"}
        for ms in (500, 1500)
    ]
    with pytest.raises(ValueError, match="画面时长不足"):
        hypit.render(tmp_path / "job", shots, {key: source})
