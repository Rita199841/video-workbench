"use client";

import {useLayoutEffect, useRef, useState} from "react";
import {captionBounds, clamp, defaultStyle, numberLabel, type CaptionStyle, type StoryShot} from "./timeline";
type Clip = {url:string; error:boolean};

function SourceClip({ url, time, playing, visible, toggle }: {
  url: string; time: number; playing: boolean; visible: boolean; toggle: () => void;
}) {
  const ref = useRef<HTMLVideoElement>(null);
  const [ready, setReady] = useState(false);
  const [failed, fail] = useState(false);
  useLayoutEffect(() => {
    const v = ref.current;
    if (!ready || !v || !v.duration) return;
    if (!visible) { v.pause(); return; }
    const local = time / 1000 % v.duration;
    // Match the renderer's wrap-from=start behaviour for short sources.
    if (Math.abs(v.currentTime - local) > (playing && !v.paused ? 0.075 : 0.002)) v.currentTime = local;
    if (!playing) v.pause();
    else if (v.paused) void v.play().catch(e => { if (e.name !== "AbortError") fail(true); });
  }, [time, playing, ready, visible]);
  if (failed) return visible ? <span>素材解码失败，请查看原片</span> : null;
  return <video ref={ref} src={url} aria-hidden muted loop playsInline preload="auto"
    onLoadedMetadata={() => setReady(true)} onError={() => fail(true)}
    className="tl-source" hidden={!visible} onClick={toggle} />;
}

type Props = {
  shot: StoryShot; index: number; editable: boolean;
  patch: (value: Partial<StoryShot>, group?: string) => void;
  pause: () => void; inspect: () => void;
};

function Caption({ shot, index, editable, patch, pause, inspect }: Props) {
  const wrap = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLTextAreaElement>(null);
  const drag = useRef<{ x: number; y: number; style: CaptionStyle; scale: number; group: string; moved: boolean } | null>(null);
  const [editing, edit] = useState(false);
  const [size, measure] = useState([0, 0]);
  const style = shot.caption_style ?? defaultStyle;
  const bounds = (s: CaptionStyle) => captionBounds(s, size[0], size[1]);
  const safe = bounds(style);
  const fit = Math.min(1, 1232 / (size[1] || 1));
  useLayoutEffect(() => {
    const el = wrap.current!;
    function update() {
      const width = el.parentElement!.getBoundingClientRect().width;
      if (width > 0) {
        measure([el.offsetWidth * 720 / width, el.offsetHeight * 720 / width]);
      }
    }
    const watcher = new ResizeObserver(update);
    watcher.observe(el);
    update();
    return () => watcher.disconnect();
  }, []);
  useLayoutEffect(() => { if (editing) input.current?.select(); }, [editing]);
  function startText() {
    if (!editable) return;
    pause(); inspect(); edit(true);
  }
  return <div ref={wrap} className="tl-caption" data-editable={editable} data-editing={editing}
    style={{ left: safe.x / 7.2 + "%", top: safe.y / 12.8 + "%",
      transform: "translate(-50%,-50%) scale(" + fit + ")",
      fontSize: (safe.font_size * 0.91 / 7.2) + "cqw" }}>
    <span aria-hidden>{shot.subtitle || "输入字幕"}</span>
    {editing && <textarea ref={input} aria-label="画面字幕" maxLength={128} rows={1}
      value={shot.subtitle} onChange={e => patch({ subtitle: e.target.value.replace(/[\r\n]+/g, " ") }, "text" + index)}
      onKeyDown={e => {
        if (!e.nativeEvent.isComposing && (e.key === "Escape" || e.key === "Enter")) {
          e.preventDefault(); e.stopPropagation(); edit(false);
        }
      }} onBlur={() => edit(false)} />}
    {editable && <button type="button" className="tl-drag" aria-label={"编辑画面字幕 " + numberLabel(index)}
      title="单击改字，拖动调整位置" onClick={e => { if (e.detail === 0) startText(); }}
      onPointerDown={e => {
        if (e.button !== 0) return;
        e.preventDefault();
        pause(); inspect();
        e.currentTarget.setPointerCapture(e.pointerId);
        const width = wrap.current!.parentElement!.getBoundingClientRect().width;
        drag.current = { x: e.clientX, y: e.clientY, style: safe, scale: 720 / width,
          group: "drag:" + e.timeStamp, moved: false };
      }}
      onPointerMove={e => {
        const d = drag.current;
        if (!d || !e.currentTarget.hasPointerCapture(e.pointerId)) return;
        const dx = e.clientX - d.x, dy = e.clientY - d.y;
        if (!d.moved && Math.hypot(dx, dy) < 3) return;
        d.moved = true;
        patch({ caption_style: bounds({ ...d.style, x: d.style.x + dx * d.scale, y: d.style.y + dy * d.scale }) }, d.group);
      }}
      onPointerUp={e => {
        if (drag.current && !drag.current.moved && !editing) startText();
        drag.current = null;
        if (e.currentTarget.hasPointerCapture(e.pointerId)) e.currentTarget.releasePointerCapture(e.pointerId);
      }}
      onLostPointerCapture={() => { drag.current = null; }}>
      {editing && <svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.4" aria-hidden>
        <path d="M8 1v14M1 8h14M5 4l3-3 3 3M5 12l3 3 3-3M4 5 1 8l3 3M12 5l3 3-3 3"/></svg>}
    </button>}
    {editing && <div className="tl-size" data-below={safe.y - size[1] / 2 < 180}
      style={{ left: "calc(50% + " + (clamp(safe.x,230,490) - safe.x) / 7.2 + "cqw)" }}
      onPointerDown={e => e.preventDefault()}>
      <button aria-label="缩小画面字幕" onClick={() => patch({ caption_style: bounds({ ...safe, font_size: safe.font_size - 2 }) })}>−</button>
      <output>{safe.font_size}</output>
      <button aria-label="放大画面字幕" onClick={() => patch({ caption_style: bounds({ ...safe, font_size: safe.font_size + 2 }) })}>＋</button>
      <button aria-label="完成改字" onClick={() => edit(false)}>✓</button>
    </div>}
  </div>;
}

export function EditPreview({ clips, version, time, playing, toggle, ...props }: Props & {
  clips: Record<string, Clip>; version?: string; time: number; playing: boolean; toggle: () => void;
}) {
  return <div className="tl-stage">
    {Object.entries(clips).map(([id, clip]) => clip.url &&
      <SourceClip key={id} url={clip.url} visible={version === id} time={time} playing={playing} toggle={toggle} />)}
    {!version || clips[version]?.error ? <span>原素材不可用，请切回成片</span> : !clips[version]?.url ?
      <span>正在加载素材…</span> : <Caption key={props.index} {...props} />}
  </div>;
}

export function PositionControls({ shot, patch, pause, index, editable }: Omit<Props,"inspect">) {
  const style = shot.caption_style ?? defaultStyle;
  return <div className="tl-position">
    {([["font_size","字号",24,88],["x","水平",36,684],["y","垂直",64,1216]] as const).map(([k,label,min,max]) =>
      <label key={k}>{label}
        <input type="range" min={min} max={max} disabled={!editable} value={style[k]} aria-label={"字幕" + label}
          onChange={e => {
            pause();
            patch({ caption_style: { ...style, [k]: clamp(Number(e.target.value),min,max) } }, k + index);
          }} />
        <output>{style[k]}</output>
      </label>)}
  </div>;
}
