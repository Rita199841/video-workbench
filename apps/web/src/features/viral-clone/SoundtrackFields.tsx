"use client";

import { Input, Modal } from "antd";
import { useEffect, useRef, useState, type ReactNode } from "react";

import type { LiveSession, Soundtrack, WordCue } from "../video-tools/live-host";

type Shot = { duration_ms: number; subtitle: string; voiceover?: string };
type Track = "narration" | "score";
const names = { narration: "原创配音", score: "商用 BGM" };
const tracks = ["narration", "score"] as const;

async function wav(file: File, duration: number) {
  if (!/\.wav$/i.test(file.name) || file.size < 44 || file.size > 6_000_000) {
    throw new Error("请选择不超过 6 MB 的 WAV 文件。");
  }
  if (!crypto.subtle) throw new Error("请使用 HTTPS 或 localhost 校验音频。");
  const buffer = await file.arrayBuffer();
  const d = new DataView(buffer);
  const tag = (offset: number) => String.fromCharCode(...new Uint8Array(buffer, offset, 4));
  let pcm = false;
  let bytes: number | undefined;
  if (tag(0) === "RIFF" && tag(8) === "WAVE" && d.getUint32(4, true) + 8 === buffer.byteLength) {
    for (let i = 12; i < buffer.byteLength;) {
      if (i + 8 > buffer.byteLength) throw new Error("WAV 文件不完整。");
      const size = d.getUint32(i + 4, true);
      const start = i + 8;
      const end = start + size + size % 2;
      if (end > buffer.byteLength) throw new Error("WAV 数据块不完整。");
      if (tag(i) === "fmt ") {
        if (pcm || size < 16) throw new Error("WAV 格式块重复或不完整。");
        const format = d.getUint16(start, true);
        const plain = format === 1 && (size === 16 || (size === 18 && d.getUint16(start + 16, true) === 0));
        const extended = format === 65534 && size === 40 && d.getUint16(start + 16, true) === 22 &&
          d.getUint16(start + 18, true) === 16 && d.getUint32(start + 24, true) === 1 &&
          d.getUint32(start + 28) === 0x00001000 && d.getUint32(start + 32) === 0x800000aa &&
          d.getUint32(start + 36) === 0x00389b71;
        pcm = (plain || extended) && d.getUint16(start + 2, true) === 1 &&
          d.getUint32(start + 4, true) === 48000 && d.getUint32(start + 8, true) === 96000 &&
          d.getUint16(start + 12, true) === 2 && d.getUint16(start + 14, true) === 16;
        if (!pcm) throw new Error("需要 48 kHz、16 位单声道 PCM WAV。");
      }
      if (tag(i) === "data") {
        if (!pcm || bytes !== undefined) throw new Error("请提供单一 PCM 音频数据块。");
        bytes = size;
      }
      i = end;
    }
  }
  if (!pcm || !bytes) throw new Error("需要 48 kHz、16 位单声道 PCM WAV。");
  if (bytes !== duration * 96) throw new Error("音频需与成片等长，请裁剪或补静音至 " + duration + " 毫秒。");
  const digest = await crypto.subtle.digest("SHA-256", buffer);
  return Array.from(new Uint8Array(digest), n => n.toString(16).padStart(2, "0")).join("");
}

// Generated from Python 3.13 unicodedata 15.1. Assigned East Asian Width W/F ranges.
// Use the same boundaries as AudioPlan, including emoji and supplementary CJK.
const wideRanges = [
  [0x1100, 0x115f], [0x231a, 0x231b], [0x2329, 0x232a], [0x23e9, 0x23ec], [0x23f0, 0x23f0],
  [0x23f3, 0x23f3], [0x25fd, 0x25fe], [0x2614, 0x2615], [0x2648, 0x2653], [0x267f, 0x267f],
  [0x2693, 0x2693], [0x26a1, 0x26a1], [0x26aa, 0x26ab], [0x26bd, 0x26be], [0x26c4, 0x26c5],
  [0x26ce, 0x26ce], [0x26d4, 0x26d4], [0x26ea, 0x26ea], [0x26f2, 0x26f3], [0x26f5, 0x26f5],
  [0x26fa, 0x26fa], [0x26fd, 0x26fd], [0x2705, 0x2705], [0x270a, 0x270b], [0x2728, 0x2728],
  [0x274c, 0x274c], [0x274e, 0x274e], [0x2753, 0x2755], [0x2757, 0x2757], [0x2795, 0x2797],
  [0x27b0, 0x27b0], [0x27bf, 0x27bf], [0x2b1b, 0x2b1c], [0x2b50, 0x2b50], [0x2b55, 0x2b55],
  [0x2e80, 0x2e99], [0x2e9b, 0x2ef3], [0x2f00, 0x2fd5], [0x2ff0, 0x303e], [0x3041, 0x3096],
  [0x3099, 0x30ff], [0x3105, 0x312f], [0x3131, 0x318e], [0x3190, 0x31e3], [0x31ef, 0x321e],
  [0x3220, 0x3247], [0x3250, 0x4dbf], [0x4e00, 0xa48c], [0xa490, 0xa4c6], [0xa960, 0xa97c],
  [0xac00, 0xd7a3], [0xf900, 0xfa6d], [0xfa70, 0xfad9], [0xfe10, 0xfe19], [0xfe30, 0xfe52],
  [0xfe54, 0xfe66], [0xfe68, 0xfe6b], [0xff01, 0xff60], [0xffe0, 0xffe6], [0x16fe0, 0x16fe4],
  [0x16ff0, 0x16ff1], [0x17000, 0x187f7], [0x18800, 0x18cd5], [0x18d00, 0x18d08], [0x1aff0, 0x1aff3],
  [0x1aff5, 0x1affb], [0x1affd, 0x1affe], [0x1b000, 0x1b122], [0x1b132, 0x1b132], [0x1b150, 0x1b152],
  [0x1b155, 0x1b155], [0x1b164, 0x1b167], [0x1b170, 0x1b2fb], [0x1f004, 0x1f004], [0x1f0cf, 0x1f0cf],
  [0x1f18e, 0x1f18e], [0x1f191, 0x1f19a], [0x1f200, 0x1f202], [0x1f210, 0x1f23b], [0x1f240, 0x1f248],
  [0x1f250, 0x1f251], [0x1f260, 0x1f265], [0x1f300, 0x1f320], [0x1f32d, 0x1f335], [0x1f337, 0x1f37c],
  [0x1f37e, 0x1f393], [0x1f3a0, 0x1f3ca], [0x1f3cf, 0x1f3d3], [0x1f3e0, 0x1f3f0], [0x1f3f4, 0x1f3f4],
  [0x1f3f8, 0x1f43e], [0x1f440, 0x1f440], [0x1f442, 0x1f4fc], [0x1f4ff, 0x1f53d], [0x1f54b, 0x1f54e],
  [0x1f550, 0x1f567], [0x1f57a, 0x1f57a], [0x1f595, 0x1f596], [0x1f5a4, 0x1f5a4], [0x1f5fb, 0x1f64f],
  [0x1f680, 0x1f6c5], [0x1f6cc, 0x1f6cc], [0x1f6d0, 0x1f6d2], [0x1f6d5, 0x1f6d7], [0x1f6dc, 0x1f6df],
  [0x1f6eb, 0x1f6ec], [0x1f6f4, 0x1f6fc], [0x1f7e0, 0x1f7eb], [0x1f7f0, 0x1f7f0], [0x1f90c, 0x1f93a],
  [0x1f93c, 0x1f945], [0x1f947, 0x1f9ff], [0x1fa70, 0x1fa7c], [0x1fa80, 0x1fa88], [0x1fa90, 0x1fabd],
  [0x1fabf, 0x1fac5], [0x1face, 0x1fadb], [0x1fae0, 0x1fae8], [0x1faf0, 0x1faf8], [0x20000, 0x2a6df],
  [0x2a700, 0x2b739], [0x2b740, 0x2b81d], [0x2b820, 0x2cea1], [0x2ceb0, 0x2ebe0], [0x2ebf0, 0x2ee5d],
  [0x2f800, 0x2fa1d], [0x30000, 0x3134a], [0x31350, 0x323af],
];

function wide(character: string) {
  const code = character.codePointAt(0)!;
  return wideRanges.some(([first, last]) => first <= code && code <= last);
}

function matches(text: string, tokens: string[]) {
  let rest = text.trim().replace(/\s+/g, " ");
  for (const [i, word] of tokens.entries()) {
    if (i > 0) {
      if (rest.startsWith(" ")) rest = rest.slice(1);
      else if (!wide(Array.from(tokens[i - 1]).at(-1)!) || !wide(Array.from(word)[0])) return false;
    }
    if (!rest.startsWith(word)) return false;
    rest = rest.slice(word.length);
  }
  return tokens.length > 0 && !rest;
}

async function cues(file: File, shots: Shot[]): Promise<WordCue[]> {
  if (!file.size || file.size > 300_000) throw new Error("请选择不超过 300 KB 的逐词 JSON。");
  const words: unknown = JSON.parse(await file.text());
  if (!Array.isArray(words) || !words.length || words.length > 300) {
    throw new Error("逐词 JSON 应为 1 至 300 个词组成的数组。");
  }
  const frame = (ms: number) => Math.round(ms * 30 / 1000);
  let start = 0, previous = 0, cursor = 0;
  const result: WordCue[] = [];
  for (const [i, shot] of shots.entries()) {
    const end = start + shot.duration_ms;
    const tokens: string[] = [];
    while (words[cursor]?.shot_number === i + 1) {
      const { shot_number, text, start_ms, end_ms } = words[cursor++];
      if (typeof text !== "string" || !text || text.length > 128 || /[\s\x00]/.test(text) ||
        !Number.isInteger(start_ms) || !Number.isInteger(end_ms) ||
        start_ms < Math.max(start, previous) || end_ms > end || frame(end_ms) <= frame(start_ms)) {
        throw new Error("请检查第 " + cursor + " 个词的内容、顺序、帧长与镜头边界。");
      }
      tokens.push(text);
      result.push({ shot_number, text, start_ms, end_ms });
      previous = end_ms;
    }
    if (!matches(shot.subtitle, tokens)) {
      throw new Error("第 " + (i + 1) + " 镜词表与字幕不符，请保留大小写和标点。");
    }
    if (shot.voiceover && !matches(shot.voiceover, tokens)) {
      throw new Error("第 " + (i + 1) + " 镜口播与词表不一致，请核对锁稿或选择静音。");
    }
    start = end;
  }
  if (cursor !== words.length) throw new Error("请按镜头顺序排列词表，镜号从 1 开始。");
  return result;
}

function Listen({ file, title }: { file: File; title: string }) {
  const [src, setSrc] = useState("");
  useEffect(() => {
    const url = URL.createObjectURL(file);
    setSrc(url);
    return () => URL.revokeObjectURL(url);
  }, [file]);
  return <audio controls preload="none" src={src || undefined} aria-label={"试听" + title} />;
}

interface Props {
  title: string;
  children: ReactNode;
  revision?: boolean;
  requireAudio?: boolean;
  shots: Shot[];
  session: LiveSession;
  story: string;
  version: string;
  disabled: boolean;
  error?: string;
  cancel: () => void;
  submit: (audio?: Soundtrack) => Promise<void>;
}

export function SoundtrackFields({
  title, children, revision, requireAudio, shots, session, story, version, disabled, error, cancel, submit,
}: Props) {
  const [voiced, setVoiced] = useState(!!requireAudio);
  const [files, setFiles] = useState<Partial<Record<Track | "words", File>>>({});
  const [proof, setProof] = useState({ narration: "", score: "" });
  const [rights, setRights] = useState(false);
  const [checked, setChecked] = useState<{ narration: string; score: string; words: WordCue[] }>();
  const [problem, setProblem] = useState("");
  const [sending, setSending] = useState(false);
  const pending = useRef<AbortController | null>(null);
  const duration = shots.reduce((total, s) => total + s.duration_ms, 0);
  const ready = !voiced || !!(checked && rights && proof.narration.trim() && proof.score.trim());
  const blocked = disabled || sending;
  useEffect(() => () => pending.current?.abort(), []);

  // Replacing one file invalidates all preflight results and the previous attestation.
  function select(kind: Track | "words", file?: File) {
    setRights(false);
    setChecked(undefined);
    setProblem("");
    setFiles(prev => ({ ...prev, [kind]: file }));
  }

  useEffect(() => {
    const { narration, score, words } = files;
    if (!narration || !score || !words) return;
    let current = true;
    Promise.all([wav(narration, duration), wav(score, duration), cues(words, shots)])
      .then(([narration, score, words]) => {
        if (narration === score) throw new Error("请分别选择独立的配音和音乐。");
        if (current) setChecked({ narration, score, words });
      }).catch(e => {
        if (current) setProblem(e instanceof SyntaxError ? "无法解析 JSON，请检查词表格式。" :
          e instanceof Error ? e.message : "无法读取文件，请重新选择。");
      });
    return () => { current = false; };
  }, [files, duration, shots]);

  async function send() {
    if (blocked || !ready || pending.current) return;
    const controller = new AbortController();
    pending.current = controller;
    setSending(true);
    setProblem("");
    try {
      if (!voiced) return await submit();
      if (!checked || !files.narration || !files.score) return;
      for (const kind of tracks) {
        await session.uploadAudio(story, version, kind, files[kind]!, checked[kind],
          AbortSignal.any([controller.signal, AbortSignal.timeout(60000)]));
      }
      if (!controller.signal.aborted) await submit({
        narration: { sha256: checked.narration, evidence: proof.narration.trim() },
        score: { sha256: checked.score, evidence: proof.score.trim() },
        words: checked.words, rights_confirmed: true,
      });
    } catch (e) {
      if (!controller.signal.aborted) setProblem(e instanceof Error && !(e instanceof TypeError || e instanceof DOMException)
        ? e.message : "连接中断，请核对制作记录后重试。");
    } finally {
      pending.current = null;
      setSending(false);
    }
  }

  return <Modal open centered width={600} title={title} cancelText="取消"
    okText={voiced ? "确认上传并生成" : "确认生成"} confirmLoading={sending}
    okButtonProps={{ id: revision ? "vt-review-confirm" : "vt-render-confirm", disabled: blocked || !ready }}
    cancelButtonProps={{ disabled: sending }} closable={!sending} keyboard={!sending}
    onCancel={() => { if (!sending) cancel(); }} onOk={send}>
    <div className="vt-drawer vt-sound">
      {children}
      <div className="vt-sound-mode" role="radiogroup" aria-label="审核片声音">
        {([false, true] as const).map(value => <label key={String(value)}>
          <input id={value ? "vt-audio-voiced" : "vt-audio-silent"} type="radio" name="vt-audio-mode"
            checked={voiced === value} disabled={blocked || (!value && requireAudio)}
            onChange={() => {
              setVoiced(value);
              setFiles({});
              setProof({ narration: "", score: "" });
              setRights(false);
              setChecked(undefined);
              setProblem("");
            }} />
          {value ? "有声 · 逐词字幕" : "静音 · 整镜字幕"}
        </label>)}
      </div>
      {!voiced ? <p className="vt-muted">仅保留画面与字幕，去除源片声音。</p> : <>
        <small className="vt-muted">
          {requireAudio
            ? "请复用同一 BGM，保留其他镜头的原配音采样和逐词起止时间。目标镜改词须重新配音。提交整片音轨与词表，返修后请听审全片。"
            : revision && "更改台词或字幕后，须重新配音并校对整片词表。"}
          两轨均需 {duration / 1000} 秒、48 kHz、16 位单声道 PCM WAV，每轨最多 6 MB。源片声音将移除。
        </small>
        <div className="vt-sound-pair">
          {tracks.map(kind => <section key={kind}>
            <label htmlFor={"vt-audio-" + kind}>{names[kind]}</label>
            <input id={"vt-audio-" + kind} type="file" accept=".wav,audio/wav" disabled={blocked}
              onChange={e => select(kind, e.currentTarget.files?.[0])} />
            {files[kind] && <Listen file={files[kind]} title={names[kind]} />}
            <Input id={"vt-audio-" + kind + "-evidence"} aria-label={names[kind] + "授权编号"}
              value={proof[kind]} maxLength={100} placeholder="授权凭据编号" disabled={blocked}
              onChange={e => { setProof({ ...proof, [kind]: e.target.value }); setRights(false); }} />
          </section>)}
        </div>
        <section>
          <label htmlFor="vt-audio-words">逐词时间码 · JSON</label>
          <input id="vt-audio-words" type="file" accept=".json,application/json" disabled={blocked}
            onChange={e => select("words", e.currentTarget.files?.[0])} />
          <details>
            <summary>查看格式与本版字幕</summary>
            <p>使用整片绝对毫秒，镜号从 1 开始。逐词保留标点，须与字幕和非空口播匹配。</p>
            <code>{'[{"shot_number":1,"text":"Blue","start_ms":450,"end_ms":825}]'}</code>
            {shots.map((s, i) => <div key={i}>镜头 {i + 1} · {s.duration_ms} ms　{s.subtitle}</div>)}
          </details>
          {checked && <small role="status">已预检 {shots.length} 镜 · {checked.words.length} 词，请核对听感与授权。</small>}
        </section>
        <label className="vt-sound-rights">
          <input type="checkbox" id="vt-audio-rights" checked={rights} disabled={blocked}
            onChange={e => setRights(e.target.checked)} />
          已核实原创配音和音乐的商用授权，允许项目内通过工程包交接独立音轨。凭据仅填编号。
        </label>
      </>}
      <small className="vt-muted">本机合成，无模型调用，不自动发布。成片须重新审核。</small>
      {(problem || error) && <span className="vt-danger" role="alert">{problem || error}</span>}
    </div>
  </Modal>;
}
