"""Project-scoped WAV intake and the immutable rights declaration for a render."""

import hashlib
import io
from array import array
from difflib import SequenceMatcher
from pathlib import Path
from typing import Annotated, Literal, Self
from uuid import UUID, uuid5

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import Field, StringConstraints, model_validator
from starlette.concurrency import run_in_threadpool

from app import assets
from app.auth import DB, Account, active_session, log_event, membership, require_editor
from app.harness import paid, storyboard
from app.harness.analysis_schema import Approval, Input
from app.integrations.hypit_audio import (
    FPS,
    MAX_BYTES,
    RATE,
    SAMPLES_PER_MS,
    AudioPlan,
    Stem,
    Word,
    check_signals,
    decode_pcm,
    frame_at,
)
from app.integrations.storage import StorageAdapter
from app.models import RenderRun

router = APIRouter(tags=["hypit-render"])
Kind = Literal["narration", "score"]
Digest = Annotated[str, StringConstraints(pattern="^[0-9a-f]{64}$")]


class AudioSource(Input):
    sha256: Digest
    evidence: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=1, max_length=100, pattern=r"^[^\x00-\x1f]+$"
        ),
    ]


class Soundtrack(Input):
    narration: AudioSource
    score: AudioSource
    words: list[Word] = Field(min_length=1, max_length=300)
    rights_confirmed: Approval

    @model_validator(mode="after")
    def distinct_and_confirmed(self) -> Self:
        if not self.rights_confirmed or self.narration.sha256 == self.score.sha256:
            raise ValueError("请分别确认原创配音、商用音乐及分轨交付权限。")
        return self

    def plan(self, version: UUID) -> AudioPlan:
        def stem(source: AudioSource, rights: str) -> Stem:
            # A stable reference to this version's declaration, not the proof text itself.
            return Stem(
                rights=rights,
                sha256=source.sha256,
                evidence_id=uuid5(version, f"{rights}:{source.sha256}:{source.evidence}"),
                allow_project_export=self.rights_confirmed,
            )

        return AudioPlan(
            narration=stem(self.narration, "original_voice"),
            score=stem(self.score, "commercial_music"),
            words=tuple(self.words),
        )


def _key(project: UUID, version: UUID, actor: UUID, kind: Kind, digest: str) -> str:
    return f"projects/{project}/soundtracks/{version}/{actor}/{kind}/{digest}.wav"


@router.post(
    "/storyboards/{run_id}/audio/{kind}",
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {"audio/wav": {"schema": {"type": "string", "format": "binary"}}},
        }
    },
)
async def upload(
    run_id: UUID,
    kind: Kind,
    script_version_id: UUID,
    sha256: Annotated[Digest, Query()],
    request: Request,
    db: DB,
    account: Account,
    store: assets.Store,
) -> dict[str, str]:
    from app.harness import renders

    def check(session):
        parent = renders._parent(db, run_id)
        member = membership(parent.project_id, db, session)
        require_editor(member)
        if not renders.enabled():
            raise HTTPException(503, "本地 Hypit 渲染尚未启用。")
        script = storyboard.locked_version(db, parent, script_version_id)
        return member, sum(s["duration_ms"] for s in script.shots)

    def authorize():
        _, duration = check(account)
        token = account.digest
        db.rollback()  # Do not hold a transaction across a slow upload.
        return token, duration

    token, duration = await run_in_threadpool(authorize)
    if request.headers.get("content-type", "").split(";")[0] != "audio/wav":
        raise HTTPException(415, "仅接受 audio/wav。")
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > MAX_BYTES:
            raise HTTPException(413, "单条音轨最大 6 MB。")
        data.extend(chunk)

    def persist():
        try:
            decode_pcm(data, sha256, duration)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        member, current = check(active_session(db, token))
        if current != duration:
            raise HTTPException(409, "分镜时长已变更。")
        paid.lock_editor(db, member.project_id, member.user_id)
        key = _key(member.project_id, script_version_id, member.user_id, kind, sha256)
        store.put(key, io.BytesIO(data))
        log_event(
            db,
            member,
            "render.audio_uploaded",
            script_version_id,
            kind=kind,
            sha256=sha256,
            size_bytes=len(data),
        )

    await run_in_threadpool(persist)
    return {"sha256": sha256}


def sources(
    store: StorageAdapter, project: UUID, version: UUID, actor: UUID, plan: AudioPlan
) -> tuple[bytes, bytes]:
    def read(kind: Kind, digest: str) -> bytes:
        with store.open(_key(project, version, actor, kind, digest)) as stream:
            raw = stream.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES or hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError("音频内容已变化。请重新上传。")
        return raw

    return read("narration", plan.narration.sha256), read("score", plan.score.sha256)


def _check_revision(
    store: StorageAdapter, base: RenderRun, shots: list[dict], plan: AudioPlan, voice: array
) -> None:
    # A correction must not silently replace the soundtrack of the entire film.
    old = Soundtrack.model_validate(base.inputs["soundtrack"]).plan(base.script_version_id)
    if plan.score.sha256 != old.score.sha256:
        raise ValueError("单镜返修需沿用原版商用音乐。")
    previous = base.inputs["shots"]
    different = [i for i, shot in enumerate(shots, 1) if shot != previous[i - 1]]
    if not different:
        if plan.words != old.words or plan.narration.sha256 != old.narration.sha256:
            raise ValueError("画面或排版返修须保留配音与逐词时间码。")
        return
    (number,) = different
    if [w for w in plan.words if w.shot_number != number] != [
        w for w in old.words if w.shot_number != number
    ]:
        raise ValueError("单镜返修不能改动其他镜头的逐词时间码。")
    key = _key(
        base.project_id, base.script_version_id, base.actor_id, "narration", old.narration.sha256
    )
    with store.open(key) as source:
        prior = decode_pcm(source.read(MAX_BYTES + 1), old.narration.sha256, base.duration_ms)
    # Match the cumulative frame boundaries used by SVML and the review player.
    elapsed = sum(s["duration_ms"] for s in shots[: number - 1])
    start = frame_at(elapsed) * (RATE // FPS)
    end = frame_at(elapsed + shots[number - 1]["duration_ms"]) * (RATE // FPS)
    if voice[:start] != prior[:start] or voice[end:] != prior[end:]:
        raise ValueError("单镜返修不能改动其他镜头的配音采样。")

    def spoken(words: list[Word]) -> list[str]:
        # Ignore only sentence-final punctuation, never decimals or signs.
        tokens = [w.text for w in words]
        tokens[-1] = tokens[-1].rstrip(".!?\u3002\uff01\uff1f")
        return tokens

    def changed(word: Word) -> bool:
        lo = max(start, word.start_ms * SAMPLES_PER_MS)
        hi = min(end, word.end_ms * SAMPLES_PER_MS)
        return voice[lo:hi] != prior[lo:hi]

    before = [w for w in old.words if w.shot_number == number]
    after = [w for w in plan.words if w.shot_number == number]
    left, right = spoken(before), spoken(after)
    for tag, i, j, k, m in SequenceMatcher(None, left, right, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        # A split/merge of the same text (e.g. nowhere -> now here) spans one retake.
        # For distinct words check each cue, even in a contiguous replacement.
        windows = before[i:j] if tag == "delete" else after[k:m]
        split_merge = j - i != m - k and "".join(left[i:j]) == "".join(right[k:m])
        required = any if split_merge else all
        if not required(changed(w) for w in windows):
            raise ValueError("台词已改变。请提供对应词段更新后的配音。")


def preflight(
    store: StorageAdapter,
    project: UUID,
    version: UUID,
    actor: UUID,
    soundtrack: Soundtrack,
    shots: list[dict],
    base: RenderRun | None,
) -> None:
    try:
        plan = soundtrack.plan(version)
        duration = plan.validate_timeline(shots)
        voice, music = sources(store, project, version, actor, plan)
        pcm = decode_pcm(voice, plan.narration.sha256, duration)
        check_signals(plan, pcm, decode_pcm(music, plan.score.sha256, duration))
        if base and base.inputs.get("soundtrack"):
            _check_revision(store, base, shots, plan, pcm)
    except OSError as exc:
        raise HTTPException(409, "请为本次锁稿上传两条音轨。") from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


def local_copy(
    directory: Path,
    store: StorageAdapter,
    project: UUID,
    version: UUID,
    actor: UUID,
    soundtrack: Soundtrack,
) -> tuple[AudioPlan, Path, Path]:
    plan = soundtrack.plan(version)
    voice, music = sources(store, project, version, actor, plan)
    narration, score = directory / "narration.wav", directory / "score.wav"
    narration.write_bytes(voice)
    score.write_bytes(music)
    return plan, narration, score
