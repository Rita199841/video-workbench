"""Offline checks for the audio handoff. All samples are generated in tmp_path."""

import hashlib
import json
import shutil
import struct
import wave
from uuid import UUID, uuid4

import pytest

from app.integrations import hypit
from app.integrations.hypit_audio import AudioPlan, prepare


def _tone(path, period, *, rate=48000, ms=1000, quiet_ms=0):
    frames = rate * ms // 1000
    quiet = rate * quiet_ms // 1000
    cycle = struct.pack("<h", -6000) * period + struct.pack("<h", 6000) * period
    samples = bytes(2 * quiet) + cycle * (frames // (2 * period) + 1)
    with wave.open(str(path), "wb") as output:
        output.setparams((1, 2, rate, frames, "NONE", "not compressed"))
        output.writeframes(samples[: 2 * frames])


def _digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _stem(path, rights):
    return {
        "rights": rights,
        "sha256": _digest(path),
        "evidence_id": str(uuid4()),
        "allow_project_export": True,
    }


@pytest.fixture
def session(tmp_path):
    root = tmp_path / "cut"
    (root / "assets").mkdir(parents=True)
    voice, music = tmp_path / "voice.wav", tmp_path / "music.wav"
    _tone(voice, 60)
    _tone(music, 80)
    shots = [
        {"duration_ms": 500, "subtitle": "Soft glow", "voiceover": "Soft glow"},
        {"duration_ms": 500, "subtitle": "折叠", "voiceover": ""},
    ]
    data = {
        "narration": _stem(voice, "original_voice"),
        "score": _stem(music, "commercial_music"),
        "words": [
            {"shot_number": 1, "text": "Soft", "start_ms": 0, "end_ms": 200},
            {"shot_number": 1, "text": "glow", "start_ms": 250, "end_ms": 500},
            {"shot_number": 2, "text": "折", "start_ms": 500, "end_ms": 700},
            {"shot_number": 2, "text": "叠", "start_ms": 800, "end_ms": 1000},
        ],
    }
    return root, shots, data, voice, music


def test_prepare_two_stems_and_recoverable_cues(session):
    root, shots, data, voice, music = session
    plan = AudioPlan.model_validate(data)
    prepare(root, shots, plan, voice, music)
    manifest = (root / "audio.json").read_bytes()
    assert AudioPlan.model_validate_json(manifest) == plan
    assert str(root.parent).encode() not in manifest
    for name in ("narration", "score"):
        with wave.open(str(root / f"assets/{name}.wav")) as track:
            assert (track.getframerate(), track.getnframes()) == (48000, 48000)
            assert (track.getnchannels(), track.getsampwidth()) == (1, 2)
            assert any(track.readframes(48000))
    assert _digest(voice) == plan.narration.sha256
    assert _digest(music) == plan.score.sha256


@pytest.mark.parametrize(
    ("name", "change"),
    [
        ("score", {"rights": "original_voice"}),
        ("narration", {"rights": "commercial_music"}),
        ("score", {"rights": "reference_only"}),
        ("score", {"evidence_id": None}),
        ("narration", {"evidence_id": str(UUID(int=0))}),
        ("score", {"evidence_id": "unknown"}),
        ("score", {"allow_project_export": False}),
        ("narration", {"allow_project_export": 1}),
        ("score", {"sha256": "unverified"}),
    ],
)
def test_reject_invalid_rights(session, name, change):
    data = session[2]
    data[name].update(change)
    with pytest.raises(ValueError):
        AudioPlan.model_validate(data)


@pytest.mark.parametrize(
    ("index", "change"),
    [
        (1, {"end_ms": 501}),  # Crosses the cut despite rounding to the same frame.
        (3, {"end_ms": 1001}),
        (1, {"start_ms": 199}),
        (2, {"start_ms": 500, "end_ms": 510}),  # Both edges quantize to frame 15.
        (2, {"start_ms": 0}),  # Shot-local time instead of an absolute cue.
        (2, {"shot_number": 3}),
        (0, {"text": "Cold"}),
    ],
)
def test_reject_invalid_word_cues(session, index, change):
    root, shots, data, voice, music = session
    data["words"][index].update(change)
    with pytest.raises(ValueError):
        prepare(root, shots, AudioPlan.model_validate(data), voice, music)
    assert not (root / "audio.json").exists()


@pytest.mark.parametrize("field", ["voiceover", "subtitle"])
def test_reject_stale_timing_after_text_revision(session, field):
    root, shots, data, voice, music = session
    shots[0][field] = "Warm glow"
    with pytest.raises(ValueError):
        prepare(root, shots, AudioPlan.model_validate(data), voice, music)


@pytest.mark.parametrize(
    "case", ["hash", "duplicate", "same_pcm", "short", "rate", "silent", "silent_word"]
)
def test_reject_invalid_audio_before_export(session, case):
    root, shots, data, voice, music = session
    if case == "hash":
        _tone(music, 40)
    elif case in {"duplicate", "same_pcm"}:
        content = bytearray(voice.read_bytes())
        if case == "same_pcm":
            # A valid extra RIFF chunk changes the file hash but not the samples.
            content[36:36] = b"JUNK" + struct.pack("<I", 8) + b"metadata"
            struct.pack_into("<I", content, 4, len(content) - 8)
        music.write_bytes(content)
    elif case == "short":
        _tone(music, 80, ms=999)
    elif case == "rate":
        _tone(music, 80, rate=44100)
    elif case == "silent":
        _tone(music, 80, quiet_ms=1000)
    else:
        _tone(voice, 60, quiet_ms=200)
        data["narration"]["sha256"] = _digest(voice)
    if case != "hash":
        data["score"]["sha256"] = _digest(music)
    with pytest.raises(ValueError, match="相同的采样" if case == "same_pcm" else None):
        prepare(root, shots, AudioPlan.model_validate(data), voice, music)
    assert not list((root / "assets").iterdir())


def test_compile_word_windows_instead_of_full_shot_titles(session, monkeypatch):
    root, shots, data, voice, music = session
    plan = AudioPlan.model_validate(data)
    prepare(root, shots, plan, voice, music)
    key = str(uuid4())
    for shot in shots:
        shot["asset_version_id"] = key
    captions = []
    monkeypatch.setattr(hypit, "_mute", lambda *_: None)
    monkeypatch.setattr(hypit, "_require_video_span", lambda *_: None)
    monkeypatch.setattr(hypit, "_caption", lambda *args: captions.append(args[-1]))
    assert hypit._compile(root, shots, {key: root / "clip.mp4"}, "", "", plan) == 30
    svml = (root / "main.svml").read_text()
    assert captions == ["Soft", "glow", "折", "叠"]
    assert 'id="word-2" from="15f" until="21f"' in svml
    assert svml.count("<audio:Track ") == 2
    assert 'audio="none" span-authority="video"' in svml
    assert 'src="./assets/narration.wav"' in svml and 'src="./assets/score.wav"' in svml


@pytest.mark.parametrize(
    ("video_change", "audio_change"),
    [
        ({}, {"codec_name": "mp3"}),
        ({}, {"duration": "0.8"}),
        ({}, {"duration": "NaN"}),
        ({}, {"start_time": "0.09"}),
        ({}, {"start_time": None}),
        ({}, {"start_time": "N/A"}),
        ({"start_time": "NaN"}, {}),
        ({"duration": "N/A"}, {}),
        ({"duration": "0.8"}, {}),
        # Each start is within one frame of zero but they differ by 40 ms.
        ({"start_time": "-0.02"}, {"start_time": "0.02", "duration": "0.98"}),
        # A small offset and excess duration can add up to a late ending.
        ({}, {"start_time": "0.02", "duration": "1.02"}),
        # Both ends are close to the target, but over one frame apart.
        ({"start_time": "0.01", "duration": "1.01"}, {"start_time": "-0.01", "duration": "0.99"}),
    ],
)
def test_reject_invalid_mixed_track(tmp_path, monkeypatch, video_change, audio_change):
    video = dict(
        codec_type="video",
        codec_name="h264",
        width=720,
        height=1280,
        avg_frame_rate="30/1",
        nb_frames="30",
        duration="1",
        start_time="0",
    )
    audio = dict(codec_type="audio", codec_name="aac", duration="1", start_time="0")
    video.update(video_change)
    audio.update(audio_change)

    def probe(directory, *args):
        assert args[0] == "ffprobe"
        return json.dumps({"streams": [video, audio]})

    monkeypatch.setattr(hypit, "_run", probe)
    with pytest.raises(RuntimeError, match="混音"):
        hypit._verify(tmp_path, "ffmpeg", "ffprobe", 30, voiced=True)


@pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="Requires FFmpeg and FFprobe"
)
@pytest.mark.parametrize("video_offset", ["0", "0.5"])
def test_verify_mixed_video_timing(tmp_path, video_offset):
    if "libx264 " not in hypit._run(tmp_path, "ffmpeg", "-hide_banner", "-encoders"):
        pytest.skip("Requires libx264 to create H.264 samples")
    hypit._run(
        tmp_path,
        "ffmpeg",
        "-v",
        "error",
        "-itsoffset",
        video_offset,
        "-f",
        "lavfi",
        "-i",
        "color=blue:size=720x1280:rate=30:duration=1",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=350:r=48000:duration=1",
        "-fps_mode",
        "passthrough",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-c:a",
        "aac",
        "final.mp4",
    )
    if video_offset == "0":
        hypit._verify(tmp_path, "ffmpeg", "ffprobe", 30, voiced=True)
    else:
        with pytest.raises(RuntimeError, match="起止偏移"):
            hypit._verify(tmp_path, "ffmpeg", "ffprobe", 30, voiced=True)


def test_reject_split_english_word(session):
    _, shots, data, *_ = session
    shots[0].update(subtitle="nowhere", voiceover="nowhere")
    data["words"][0]["text"] = "now"
    data["words"][1]["text"] = "here"
    with pytest.raises(ValueError, match="词表"):
        AudioPlan.model_validate(data).validate_timeline(shots)


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="Requires FFmpeg")
@pytest.mark.parametrize("silent", [True, False])
def test_decode_mixed_track(tmp_path, silent):
    # Exercise actual AAC decoding while making video metadata independent of libx264.
    signal = "anullsrc=r=48000:cl=mono" if silent else "sine=frequency=350:r=48000"
    hypit._run(
        tmp_path,
        "ffmpeg",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        "color=blue:size=64x64:rate=30",
        "-f",
        "lavfi",
        "-i",
        signal,
        "-t",
        "1",
        "-c:v",
        "mpeg4",
        "-c:a",
        "aac",
        "final.mp4",
    )
    if silent:
        with pytest.raises(RuntimeError, match="混音静音"):
            hypit._decode(tmp_path, "ffmpeg", 30, voiced=True)
    else:
        hypit._decode(tmp_path, "ffmpeg", 30, voiced=True)
    assert not list(tmp_path.rglob("mix.pcm"))
