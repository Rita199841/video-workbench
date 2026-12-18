"use client";

import { useEffect, useRef, useState } from "react";
import { Icon } from "../video-tools/Scene";
import type { LiveSession } from "../video-tools/live-host";
import { useVideoTools } from "../video-tools/VideoToolsProvider";
import { isSwap, modes, risks, timecode, type Spec, type TrackBSlot } from "./slots";

function Media({ session, versionId, seconds, playing, remember }: {
  session: LiveSession; versionId: string; seconds: number; playing: boolean;
  remember?: (id: string, thumb: string) => void;
}) {
  const [url, setUrl] = useState("");
  useEffect(() => {
    let active = true;
    let localUrl = "";
    session.fetchVideo(versionId).then(blob => {
      if (!active) return;
      localUrl = URL.createObjectURL(blob);
      setUrl(localUrl);
    }).catch(() => { if (active) fail("素材读取失败，请核对项目权限和文件。"); });
    return () => { active = false; if (localUrl) URL.revokeObjectURL(localUrl); };
  }, [session, versionId]);
  const ref = useRef<HTMLVideoElement>(null);
  const [ready, loaded] = useState(false);
  const [failed, fail] = useState("");
  useEffect(() => {
    const video = ref.current;
    if (!ready || !video?.duration) return;
    const local = seconds % video.duration;
    if (Math.abs(video.currentTime - local) > (playing ? 0.12 : 0.002)) video.currentTime = local;
    if (!playing) video.pause();
    else if (video.paused) void video.play().catch(() => {});
  }, [ready, playing, seconds]);
  useEffect(() => {
    const video = ref.current;
    if (!url || !video || !remember) return;
    // Canvas needs a presented frame. Metadata alone can produce a black thumbnail.
    const capture = () => {
      if (!video.isConnected || !video.videoWidth || video.readyState < 2) return;
      const canvas = document.createElement("canvas");
      canvas.width = 144; canvas.height = 112;
      const ctx = canvas.getContext("2d", {willReadFrequently: true});
      if (!ctx) return;
      const scale = Math.max(canvas.width/video.videoWidth, canvas.height/video.videoHeight);
      const w = video.videoWidth*scale, h = video.videoHeight*scale;
      ctx.drawImage(video, (canvas.width-w)/2, (canvas.height-h)/2, w, h);
      remember(versionId, canvas.toDataURL("image/jpeg", .7));
    };
    const frame = video.requestVideoFrameCallback?.(capture);
    // A paused first frame can predate callback registration on cached previews.
    let timer: number | undefined;
    const fallback = () => { timer = window.setTimeout(capture, 150); };
    if (video.readyState >= 3) fallback();
    else video.addEventListener("canplay", fallback, {once:true});
    return () => {
      if (frame != null) video.cancelVideoFrameCallback(frame);
      video.removeEventListener("canplay", fallback);
      window.clearTimeout(timer);
    };
  }, [url, versionId, remember]);
  if (!url || failed) return <span>{failed || "读取素材中…"}</span>;
  return <video src={url} ref={ref} muted loop playsInline onLoadedMetadata={() => loaded(true)}
    onError={() => fail("浏览器无法解码，请先生成 720p 预览代理。")} />;
}

export function Stage({ slot, index, caption, blocked, review, referenceId, remember }: {
  slot: TrackBSlot; index: number; caption?: string; blocked?: string; review?: boolean;
  referenceId?: string; remember?: (id: string, thumb: string) => void;
}) {
  const { session } = useVideoTools();
  const duration = Math.round((slot.endSec-slot.startSec)*1000);
  const [elapsed, seek] = useState(0);
  const [playing, play] = useState(false);
  const dual = isSwap(slot);
  const version = dual ? slot.swapSourceVersionId : slot.clipVersionId;
  // A shared full-length source uses the timeline window. Standalone clips start at zero.
  const start = dual && version === referenceId ? slot.startSec : 0;
  const cjk = caption && /[\u3400-\u9fff]/.test(caption) && !/\s/.test(caption);
  const words = cjk ? Array.from(new Intl.Segmenter("zh", {granularity:"word"}).segment(caption), s => s.segment)
    : caption?.trim().split(/\s+/).filter(Boolean) ?? [];
  const word = Math.min(words.length-1, Math.floor(elapsed * words.length / duration));
  useEffect(() => {
    if (!playing) return;
    const start = performance.now();
    let frame = 0;
    function tick(now: number) {
      const next = elapsed + Math.max(0, Math.round(now - start));
      seek(Math.min(duration, next));
      if (next >= duration) play(false);
      else frame = requestAnimationFrame(tick);
    }
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
    // While playing, the starting position is fixed. Scrubbing always pauses first.
  }, [playing, duration]);

  return <section className="tb-stage" aria-label="槽位预览">
    <div className="tb-stage-title vt-row">
      <div className="vt-inline"><Icon name={dual ? "swap" : "clone"}/>
        <h3>{review ? "关键镜头先验" : dual ? "替换对照" : "画面预览"}</h3>
        <span className="vt-muted">镜头 {slot.id}</span></div>
      <span className="vt-muted">9:16 · 素材预览</span>
    </div>
    <div className="tb-screen">
      {blocked ? <div className="tb-error" role="alert">{blocked}</div> :
        (dual ? ["Before · 授权底片", "目标参考 · 非成片"] : [""]).map((name,i) =>
          <div className="tb-frame" key={i}>
            <Media key={i && dual ? slot.visualLockVersionId : version}
              versionId={i && dual ? slot.visualLockVersionId : version} session={session}
              seconds={(i ? 0 : start) + elapsed/1000} playing={playing} remember={remember} />
            {name && <b className="tb-frame-tag">{name}</b>}
            {!dual && words.length > 0 && <div className="tb-words">{words.map((w,i) =>
              <span key={i} className={i === word ? "is-lit" : ""}>{w}{!cjk && " "}</span>)}</div>}
          </div>)}
    </div>
    <div className="tb-playback">
      <button type="button" onClick={() => { if (elapsed === duration) seek(0); play(!playing); }}
        aria-label={playing ? "暂停" : "播放镜头"} disabled={!!blocked}>
        <svg viewBox="0 0 20 20" width="16" fill="currentColor">
          <path d={playing ? "M4 3h4v14H4zM12 3h4v14h-4z" : "M5 2l13 8-13 8z"}/>
        </svg>
      </button>
      <span>{timecode(slot.startSec + elapsed/1000)} / {timecode(slot.endSec)}</span>
      <input type="range" value={elapsed} min={0} max={duration} step={1} disabled={!!blocked}
        aria-label="镜头进度" onChange={e => { play(false); seek(Number(e.target.value)); }}/>
      <span>{dual ? "净片 · 无字幕" : "逐词字幕"}</span>
    </div>
  </section>;
}

export function Track({ slots, index, specs, select, errors, thumbs }: {
  slots: TrackBSlot[]; index: number; specs?: Spec[]; select?: (i: number) => void; errors?: string[];
  thumbs?: Record<string, string>;
}) {

  function tile(slot: TrackBSlot, i: number) {

    const thumbnail = thumbs?.[isSwap(slot) ? slot.swapSourceVersionId : slot.clipVersionId];
    return thumbnail && !errors?.[i] ? <img src={thumbnail} alt="" /> : <Icon name={isSwap(slot) ? "swap" : "clone"} />;
  }
  return <section className="tb-track">
    <div className="vt-row">
      <div className="vt-inline"><h3>镜头槽位</h3><span className="vt-muted">{slots.length} 镜 · {timecode(slots.at(-1)!.endSec)}</span></div>
      <span className="vt-muted">Hypit SVML · 锁定分镜 · 预览字幕节奏为示意</span>
    </div>
    <div className="tb-strip">
      {slots.map((slot,i) => <button key={slot.id} type="button" disabled={!select}
        aria-pressed={i===index} data-swap={isSwap(slot)} onClick={() => select?.(i)}>
        <span className="tb-tile">
          {tile(slot,i)}
          <b>{slot.id}</b>
        </span>
        <span className="tb-meta">
          <b>{specs?.[i]?.title ?? modes[slot.mode]}</b>
          <span>{timecode(slot.startSec)} – {timecode(slot.endSec)}</span>
          <span><strong>{modes[slot.mode]}</strong> <em data-risk={slot.risk}>{errors?.[i] ? "需检查" : risks[slot.risk]}</em></span>
        </span>
      </button>)}
    </div>
  </section>;
}
