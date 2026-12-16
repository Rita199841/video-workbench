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
  let bytes = 0;
  if (tag(0) === "RIFF" && tag(8) === "WAVE") {
    for (let i = 12; i + 8 <= buffer.byteLength;) {
      const size = d.getUint32(i + 4, true);
      const start = i + 8;
      if (start + size > buffer.byteLength) throw new Error("WAV 文件不完整。");
      if (tag(i) === "fmt " && size >= 16) {
        const format = d.getUint16(start, true);
        pcm = (format === 1 || (format === 65534 && size >= 40 && d.getUint32(start + 24, true) === 1)) &&
          d.getUint16(start + 2, true) === 1 && d.getUint32(start + 4, true) === 48000 &&
          d.getUint16(start + 14, true) === 16;
      }
      if (tag(i) === "data") { bytes = size; break; }
      i = start + size + (size % 2);
    }
  }
  if (!pcm || !bytes) throw new Error("需要 48 kHz、16 位单声道 PCM WAV。");
  if (bytes !== duration * 96) throw new Error("音频需与成片等长，请裁剪或补静音至 " + duration + " 毫秒。");
  const digest = await crypto.subtle.digest("SHA-256", buffer);
  return Array.from(new Uint8Array(digest), n => n.toString(16).padStart(2, "0")).join("");
}

// A space can be omitted at a CJK boundary, never inside an English word.
function matches(text: string, tokens: string[]) {
  const wide = /[\u1100-\u115f\u2e80-\ua4cf\uac00-\ud7a3\uf900-\ufaff\ufe10-\ufe6f\uff01-\uff60\uffe0-\uffe6\u{20000}-\u{3fffd}]/u;
  let rest = text.trim().replace(/\s+/g, " ");
  for (const [i, word] of tokens.entries()) {
    if (i > 0) {
      if (rest.startsWith(" ")) rest = rest.slice(1);
      else if (!wide.test(Array.from(tokens[i - 1]).at(-1)!) || !wide.test(Array.from(word)[0])) return false;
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
