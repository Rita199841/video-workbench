import { Alert, Checkbox, Input, Modal, Select, Spin } from "antd";
import { useEffect, useState, type ReactNode } from "react";
import type { Plan, PublishApi, Source } from "./api";

export interface DialogProps {
  api: PublishApi;
  busy: boolean;
  error: string;
  cancel: () => void;
  submit: (payload: object, send: (key: string) => Promise<string>) => void;
}

interface Frame extends DialogProps {
  title: string;
  ok: string;
  ready: boolean;
  save: () => void;
  children: ReactNode;
  width?: number;
  readOnly?: boolean;
}

export function Dialog({ title, ok, ready, children, save, busy, error, cancel, readOnly, width = 640 }: Frame) {
  return <Modal open centered width={width} title={title} okText={ok} cancelText="取消"
    closable={!busy} mask={{ closable: false }} keyboard={!busy} onCancel={cancel}
    confirmLoading={busy} okButtonProps={{ disabled: !ready || busy }} cancelButtonProps={{ disabled: busy }}
    footer={readOnly ? null : undefined} onOk={() => !readOnly && ready && !busy && save()}>
    <div className="vt-drawer vt-stack pub-window">
      {children}
      {error && <Alert type="error" showIcon title={error} />}
    </div>
  </Modal>;
}

function offset(date: Date) {
  const minutes = -date.getTimezoneOffset();
  const digits = (n: number) => String(n).padStart(2, "0");
  return (minutes < 0 ? "-" : "+") + digits(Math.floor(Math.abs(minutes) / 60)) + ":" + digits(Math.abs(minutes) % 60);
}

export function timeLabel(value: string) {
  const date = new Date(value);
  return localInput(date).replace("T", " ") + " UTC" + offset(date);
}

// Preserve the offset at the chosen date, including daylight saving changes.
function localInput(date: Date) {
  return new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
}

function schedule(value: string) {
  const date = new Date(value);
  if (!Number.isFinite(date.getTime()) || localInput(date) !== value || date.getTime() <= Date.now()) return "";
  return value + ":00" + offset(date);
}

function secureLink(link: string) {
  if (!/^https:\/\//i.test(link) || /[\\\s]/.test(link) || !URL.canParse(link)) return false;
  const url = new URL(link);
  return !url.username && !url.password && !url.port;
}

interface EditProps extends DialogProps {
  sources: Source[];
  initial?: string;
  previous?: Plan;
  product: string;
}

export function PlanEditor({ sources, initial, previous, product, ...props }: EditProps) {
  const { busy, submit, api } = props;
  const [candidate, setCandidate] = useState(initial ?? (sources.length === 1 ? sources[0].candidate_id : undefined));
  const source = sources.find(row => row.candidate_id === candidate);
  const [account, setAccount] = useState(previous?.account ?? "");
  const [title, setTitle] = useState(previous?.title ?? source?.title ?? "");
  const [tags, setTags] = useState(previous?.hashtags ?? source?.hashtags ?? []);
  const [link, setLink] = useState(previous?.product_url ?? "");
  const [time, setTime] = useState(previous ? localInput(new Date(previous.scheduled_at)) : "");
  const planned = schedule(time);
  const count = Array.from(title.trim()).length;
  const validTags = tags.length >= 3 && tags.length <= 8 && tags.every(t => /^#[\p{L}\p{N}_]{1,127}$/u.test(t))
    && new Set(tags.map(t => t.normalize("NFC").toLowerCase())).size === tags.length;
  const validAccount = /^@?[A-Za-z0-9_.-]{1,64}$/.test(account.trim());
  const validLink = secureLink(link.trim());
  const ready = !!source && !source.blockers.length && validAccount && validLink && !!planned &&
    count > 0 && count <= 160 && !/[\r\n]/.test(title) && validTags;

  function save() {
    if (!source) return;
    const data = { previous_id: previous?.id ?? null, candidate_id: source.candidate_id,
      account: account.trim(), title: title.trim(), hashtags: tags, product_url: link.trim(), scheduled_at: planned };
    submit(data, async key => {
      await api.write(key, data);
      return previous ? "已保留旧版，请重新完成 G3。" : "计划已保存，请逐项确认 G3。";
    });
  }

  return <Dialog {...props} title={previous ? "修订计划 · v" + previous.version : "新建发布计划"}
    ok={previous ? "保存为新版" : "保存计划"} ready={ready} save={save}>
    <div className="pub-field">
      <label htmlFor="pub-source">已选成片与预选标题 · {product}</label>
      <Select id="pub-source" value={candidate} disabled={busy || !!previous} placeholder="选择一条已配标题的成片"
        options={sources.map(item => ({ value: item.candidate_id, label: item.label + " · " + item.title }))}
        onChange={id => {
          const row = sources.find(s => s.candidate_id === id)!;
          setCandidate(id);
          setTitle(row.title);
          setTags(row.hashtags);
        }} />
      {source && <span className="vt-muted">候选 v{source.version} · {source.title} · {source.hashtags.join(" ")}</span>}
    </div>
    {source && source.blockers.length > 0 && <Alert type="warning" title={source.blockers.join(" · ")} />}
    {previous && <Alert showIcon type="warning" title="保存后仅本计划需重做 G3，旧版及原交接记录保留。"
      description={previous.candidate_id !== source?.candidate_id ?
        "预选标题已变化。请对照当前候选，核实下方沿用的旧版计划文案。" : undefined} />}
    <div className="pub-columns">
      <div className="pub-field">
        <label htmlFor="pub-account">发布账号</label>
        <Input id="pub-account" value={account} disabled={busy} maxLength={65} placeholder="@account"
          onChange={e => setAccount(e.target.value)} autoComplete="off" />
        {account && !validAccount && <span className="vt-danger">请用 1–64 位英文、数字、点、横线或下划线。</span>}
      </div>
      <div className="pub-field">
        <label htmlFor="pub-time">排期 · {Intl.DateTimeFormat().resolvedOptions().timeZone}</label>
        <Input id="pub-time" type="datetime-local" value={time} disabled={busy} onChange={e => setTime(e.target.value)} />
        {time && (planned ? <span className="vt-muted">{timeLabel(planned)}</span> :
          <span className="vt-danger">请填写有效的未来时间。</span>)}
      </div>
    </div>
    <div className="pub-field">
      <label htmlFor="pub-link">商品链接</label>
      <Input id="pub-link" type="url" maxLength={2048} placeholder="https://" value={link} disabled={busy}
        onChange={e => setLink(e.target.value)} />
      {link && !validLink && <span className="vt-danger">请使用标准 HTTPS 商品链接，移除空格和登录凭据。</span>}
    </div>
    <div className="pub-field">
      <label htmlFor="pub-title">最终标题 · {count} / 160</label>
      <Input id="pub-title" value={title} disabled={busy} onChange={e => setTitle(e.target.value)} />
      {count > 160 && <span className="vt-danger">标题不能超过 160 个字符。</span>}
    </div>
    <div className="pub-field">
      <label htmlFor="pub-tags">标签 · 3 至 8 个，回车或空格分隔</label>
      <Select id="pub-tags" mode="tags" value={tags} disabled={busy} tokenSeparators={[" ", ",", "，"]}
        options={source?.hashtags.map(value => ({ value }))} onChange={setTags} />
      {!validTags && <span className="vt-danger">标签以 # 开头，只用文字、数字或下划线，不区分大小写去重。</span>}
    </div>
    <p className="vt-muted">文案仅保存在此计划，标题库预选和其他账号不变。排期仅供核对，不会定时发布。</p>
  </Dialog>;
}

const checks = ["已核对最终视频和声音", "账号正确", "标题与商品事实相符", "标签正确", "商品链接对应本商品", "排期与时区正确"];

export function ConfirmPlan({ plan, product, readOnly, ...props }: DialogProps & { plan: Plan; product: string; readOnly?: boolean }) {
  const { api, busy, submit } = props;
  const [url, setUrl] = useState("");
  const [playable, setPlayable] = useState(false);
  const [issue, setIssue] = useState("");
  const [marked, setMarked] = useState<boolean[]>([]);
  useEffect(() => {
    const controller = new AbortController();
    let src = "";
    api.video(plan, controller.signal).then(blob => {
      if (!controller.signal.aborted) {
        src = URL.createObjectURL(blob);
        setUrl(src);
      }
    }).catch(e => {
      if (!controller.signal.aborted) setIssue(e instanceof Error ? e.message : "成片加载失败。");
    });
    return () => { controller.abort(); if (src) URL.revokeObjectURL(src); };
  }, [api, plan]);

  const ready = playable && !issue && checks.every((_, index) => marked[index]);
  function save() {
    submit({ confirm: plan.id, digest: plan.digest }, async key => {
      await api.confirm(key, plan);
      return "G3 已确认。可勾选本计划导出本地交接包。";
    });
  }
  return <Dialog {...props} readOnly={readOnly} title={(readOnly ? "成片预览 · 计划 v" : "G3 发布前确认 · 计划 v") + plan.version} ok="确认通过 G3" width={740} ready={ready} save={save}>
    <div className="pub-preview">
      <div className="pub-player">
        {url ? <video controls playsInline preload="auto" aria-label={readOnly ? "计划成片预览" : "G3 最终成片"} src={url}
          onLoadedData={() => setPlayable(true)} onError={() => setIssue("当前浏览器无法播放，暂不能确认。")} /> :
          !issue && <Spin />}
      </div>
      <div className="vt-box dark">
        <span className="vt-muted">{plan.label} · {product}</span>
        <b>{plan.account} · {timeLabel(plan.scheduled_at)}</b>
        <strong className="pub-copy">{plan.title}</strong>
        <span className="pub-tags">{plan.hashtags.join(" ")}</span>
        <p>{plan.product_url}</p>
        {url && <small className="vt-muted">视频 SHA-256 已核对 · {plan.video_sha256.slice(0, 12)}</small>}
      </div>
    </div>
    {issue && <Alert type="error" showIcon title={issue} />}
    {!readOnly && <><div className="pub-columns">
      {checks.map((label, i) => <Checkbox key={label} checked={!!marked[i]} disabled={busy || (!i && !playable)}
        onChange={e => setMarked(checks.map((_, j) => j === i ? e.target.checked : !!marked[j]))}>{label}</Checkbox>)}
    </div>
    <p className="vt-muted">仅确认此版计划，可供本地导出。修改音画须返回 G2，修改计划需重新确认。</p></>}
  </Dialog>;
}
