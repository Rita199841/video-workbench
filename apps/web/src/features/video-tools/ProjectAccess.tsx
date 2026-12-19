"use client";

import { Alert, App, Button, Checkbox, Form, Input, InputNumber, Modal } from "antd";
import { useEffect, useState } from "react";
import { canEdit, money, scopes } from "./host-adapter";
import { login, type Balance, type Charge, type ChargeInput, type LiveSession } from "./live-host";
import type { Project } from "./types";

export function SignIn({ origin, online, onLogin }: { origin: string; online: boolean; onLogin: (s: LiveSession) => void }) {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  return (
    <div className="vt wb-login">
      <main className="wb-signin">
        <div className="wb-cover">
          <div className="wb-logo"><i />视频工作台</div>
          <div className="wb-film" aria-hidden><span /><span /><span /></div>
          <div><h1>从灵感到成片</h1><p>参考拆解　/　视频生产　/　审核交付</p></div>
        </div>
        <div className="wb-login-form">
        <span className="wb-muted">{online ? "●  API 已连接" : "API 暂不可达，请检查服务"}</span>
        <h2>登录工作台</h2>
        <p className="wb-muted">使用管理员分配的账号进入项目</p>
        {error && <Alert type="error" title={error} />}
        <Form layout="vertical" onFinish={async ({ username, password }) => {
          setError("");
          setBusy(true);
          try {
            onLogin(await login(origin, username, password));
          } catch (e) {
            setError(e instanceof Error ? e.message : "登录失败。");
          } finally {
            setBusy(false);
          }
        }}>
          <Form.Item name="username" label="账号" rules={[{ required: true }]}>
            <Input autoComplete="username" />
          </Form.Item>
          <Form.Item name="password" label="密码" rules={[{ required: true }]}>
            <Input.Password autoComplete="current-password" />
          </Form.Item>
          <Button type="primary" htmlType="submit" loading={busy} block>登录工作台</Button>
        </Form>
        </div>
      </main>
    </div>
  );
}

interface Props {
  section: "ledger" | "assets";
  close: () => void;
  project: Project;
  session: LiveSession;
  busy: boolean;
  execute: <T>(work: () => Promise<T>) => Promise<T | undefined>;
}

export function ProjectAccess({ section, close, project, session, busy, execute }: Props) {
  const [balance, setBalance] = useState<Balance>();
  const [entries, setEntries] = useState<Charge[]>([]);
  const [review, setReview] = useState<Charge>();
  const [form] = Form.useForm<ChargeInput>();
  const [limit, setLimit] = useState<number | null>(null);
  const [confirmed, setConfirmed] = useState(false);
  const { message } = App.useApp();

  const [video, setVideo] = useState<{ url: string; name: string }>();
  useEffect(() => () => {
    if (video) URL.revokeObjectURL(video.url);
  }, [video]);

  const [failure, setFailure] = useState(false);
  useEffect(() => {
    if (section !== "ledger") return;
    let current = true;
    Promise.all([session.summary(project.id), session.entries(project.id)])
      .then(([summary, charges]) => {
        if (!current) return;
        setLimit(summary.limit_cents);
        setBalance(summary);
        setEntries(charges);
      }).catch(() => { if (current) setFailure(true); });
    return () => { current = false; };
  }, [section, session, project.id]);

  async function refreshLedger() {
    const current = await execute(() => Promise.all([
      session.summary(project.id), session.entries(project.id),
    ]));
    if (!current) return;
    setLimit(current[0].limit_cents);
    setBalance(current[0]);
    setEntries(current[1]);
    setReview(undefined);
    form.resetFields();
  }

  return (
    <Modal title={(section === "assets" ? "素材库" : "费用台账") + " · " + project.name} open
      footer={null} closable={!busy} mask={{ closable: !busy }} keyboard={!busy} onCancel={close}>
      {section === "ledger" && !balance && (failure ?
        <Alert type="error" title="费用加载失败，请重新打开台账。"/> : <p>读取费用中…</p>)}
      {balance && <div className="vt-stack">
          <div>预算 {money(balance.limit_cents)} · 可用 {money(balance.available_cents)}</div>
          <div>已确认 {money(balance.confirmed_cents)} · 预估 {money(balance.estimated_cents)} · 已预留 {money(balance.reserved_cents)} · 待核实 {balance.pending_count} 笔</div>
          {balance.pending_count > 0 && <div role="status">待核费用仅暂停同类任务，其他任务仍须满足项目预算。</div>}
          <details open>
            <summary style={{ cursor: "pointer" }}>费用明细与凭据（{entries.length}）</summary>
            <div className="vt-stack" style={{ marginTop: 12 }}>
              {entries.map(row => <div className="vt-row" key={row.id}>
                <div style={{ overflowWrap: "anywhere" }}>
                  <b>{row.tool} · {row.amount_cents === null ? "待核实" : (row.billing_status === "estimated" ? "预估 " : "已确认 ") + money(row.amount_cents)}</b>
                  <div>凭据 {row.evidence} · 事件 {row.event_key}</div>
                  <div>初始记录 {row.reported_cents === null ? "未知" : money(row.reported_cents)} · 版本 {row.revision}</div>
                </div>
                {project.role === "admin" && <Button disabled={busy} onClick={() => {
                  setReview(row);
                  form.resetFields();
                  form.setFieldsValue({ amount_cents: row.amount_cents ?? row.reported_cents });
                }}>{row.billing_status === "confirmed" ? "更正费用" : "核实费用"}</Button>}
              </div>)}
              {canEdit(project.role) && <Form form={form} layout="vertical" disabled={busy}
                onFinish={async values => {
                  const amount = values.amount_cents ?? null;
                  const result = await execute(() => {
                    if (!review) return session.register(project.id, { ...values, amount_cents: amount });
                    if (amount === null) throw new Error("请填写核实总额。");
                    return session.reconcile(review, amount, values.evidence);
                  });
                  if (!result) return;
                  message.success(result.billing_status === "pending" ? "已登记，等待管理员核实。" : "费用已确认。");
                  await refreshLedger();
                }}>
                {review ? <div>核对 {review.tool} · {review.event_key}，填写更正后的总额。</div> : <>
                  <Form.Item name="event_key" label="收费事件编号（重试沿用同一编号）" rules={[{ required: true, whitespace: true }]}>
                    <Input maxLength={128} />
                  </Form.Item>
                  <Form.Item name="tool" label="费用工具" rules={[{ required: true, whitespace: true }]}>
                    <Input maxLength={128} />
                  </Form.Item>
                </>}
                <Form.Item name="evidence" label={review ? "核实或更正理由" : "费用凭据或来源"} rules={[{ required: true, whitespace: true }]}>
                  <Input maxLength={128} />
                </Form.Item>
                <Form.Item name="amount_cents" label={review ? "核实总额（分）" : "申报金额（分，未知留空）"}
                  rules={[{ required: !!review, message: "请填核实总额，免费填零并说明依据" }]}>
                  <InputNumber min={0} max={1e12} precision={0} />
                </Form.Item>
                <div className="vt-inline">
                  <Button type="primary" htmlType="submit">{review ? "确认核实结果" : "登记费用"}</Button>
                  {review && <Button onClick={() => { setReview(undefined); form.resetFields(); }}>取消核实</Button>}
                  {!review && <span>{project.role === "admin" ? "管理员填写金额后直接确认" : "待管理员核实后计入消费"}</span>}
                </div>
              </Form>}
            </div>
          </details>
          {project.role === "admin" &&
            <div className="vt-inline">
              <label htmlFor="vt-budget">预算上限（分）</label>
              <InputNumber id="vt-budget" min={0} max={1e12} precision={0} value={limit}
                onChange={setLimit} disabled={busy} />
              <Button disabled={busy || limit === null} onClick={async () => {
                if (limit === null) return;
                const changed = await execute(() => session.setLimit(project.id, limit));
                if (changed) {
                  setBalance(changed);
                  message.success("预算已保存。");
                }
              }}>保存预算</Button>
            </div>}
        </div>}
        {section === "assets" && <div className="vt-stack">
          {canEdit(project.role) && <>
            <Checkbox checked={confirmed} onChange={e => setConfirmed(e.target.checked)}>
              我确认该 MP4 为项目自有实拍，允许用于制作
            </Checkbox>
            <label>上传自有实拍（MP4，最长 5 分钟，大小以服务端配置为准）
              <input type="file" accept="video/mp4,.mp4" disabled={!confirmed || busy}
                onChange={async e => {
                  const file = e.target.files?.[0];
                  e.target.value = "";
                  if (!file || !confirmed) return;
                  const result = await execute(() => session.uploadOriginal(project.id, file));
                  if (result) {
                    setConfirmed(false);
                    message.success("自有实拍已入库。");
                  }
                }} />
            </label>
          </>}
          <div>项目素材共 {project.assets.length} 条。仅供参考的文件不进入制作素材池。</div>
          {project.assets.map(item => (
            <div key={item.versionId} className="vt-row">
              <span style={{ overflowWrap: "anywhere" }}>{item.name} · {scopes[item.scope]}
                {!!item.similarAssetIds?.length && <small style={{display:"block",color:"var(--vw-status-warning)"}}>
                  与「{project.assets.find(a=>a.id===item.similarAssetIds?.[0])?.name || "已有素材"}」
                  {item.similarAssetIds.length>1 ? "等 "+item.similarAssetIds.length+" 条素材" : ""}画面高度相似
                </small>}</span>
              <Button size="small" disabled={busy} onClick={async () => {
                const blob = await execute(() => session.fetchVideo(item.versionId));
                if (blob) setVideo({ url: URL.createObjectURL(blob), name: item.name });
              }}>预览 MP4</Button>
            </div>
          ))}
          {video && <>
            <video controls src={video.url} style={{ width: "100%", maxHeight: 300 }} />
            <a download={video.name} href={video.url}>下载所选原片</a>
          </>}
        </div>}
    </Modal>
  );
}
