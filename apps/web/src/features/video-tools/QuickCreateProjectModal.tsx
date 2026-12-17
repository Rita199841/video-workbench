"use client";

import { Button, Form, Input, Modal } from "antd";
import { useState } from "react";

import { Icon } from "./Scene";
import type { ProjectInput } from "./types";

interface Props {
  busy: boolean;
  compact?: boolean;
  live?: boolean;
  current?: ProjectInput;
  create: (data: ProjectInput) => Promise<boolean>;
}

function lines(value?: string): string[] {
  return [...new Set((value ?? "").split(/\r?\n/).map(s => s.trim()).filter(Boolean))];
}

export function QuickCreateProjectModal({ busy, compact, live, current, create }: Props) {
  const [open, setOpen] = useState(false);
  const pack = current?.pack_config;
  const structured = typeof pack?.brief === "object";
  const title = current ? "项目配置" : "快速新建项目";
  const required = [{ required: true, whitespace: true, message: "请输入有效内容" }];
  return <>
    <Button icon={current ? undefined : <Icon name="plus" />} size={current ? "small" : "middle"}
      aria-label={title} title={title} disabled={busy} onClick={() => setOpen(true)}>
      {compact ? null : title}
    </Button>
    <Modal title={title} open={open} destroyOnHidden footer={null}
      closable={!busy} onCancel={() => !busy && setOpen(false)}>
      <Form layout="vertical" disabled={busy} initialValues={{
        name: current?.name, product: current?.product, claims: current?.claims.join("\n"),
        forbidden: current?.forbidden.join("\n"), locale: pack?.locale, tone: pack?.tone,
        brief: structured ? undefined : pack?.brief, banned_words: pack?.banned_words?.join("\n"),
        conflicting_terms: pack?.conflicting_terms?.join("\n"),
      }} onFinish={async values => {
        const data: ProjectInput = {
          name: values.name.trim(), product: values.product.trim(),
          claims: lines(values.claims), forbidden: lines(values.forbidden),
          pack_config: {
            ...(values.locale !== undefined && { locale: values.locale.trim() }),
            ...(values.tone !== undefined && { tone: values.tone.trim() }),
            ...(!structured && values.brief !== undefined && { brief: values.brief.trim() }),
            banned_words: lines(values.banned_words),
            conflicting_terms: lines(values.conflicting_terms),
          },
        };
        if (await create(data)) setOpen(false);
      }}>
        <Form.Item name="name" label="项目名称" rules={required}><Input maxLength={128} /></Form.Item>
        <Form.Item name="product" label="商品或自定义品类" rules={required}
          extra={live && !current ? "新项目预算为零，请在项目素材与预算中设置。" : undefined}>
          <Input maxLength={128} placeholder="填写实际商品名称或品类" />
        </Form.Item>
        <Form.Item name="claims" label="已核实卖点（每行一条）">
          <Input.TextArea rows={2} placeholder="B 线生成分镜前至少填写一条" />
        </Form.Item>
        <Form.Item name="forbidden" label="项目禁词（每行一条）"><Input.TextArea rows={2} /></Form.Item>
        <details>
          <summary style={{ cursor: "pointer" }}>语言、内容要求与用词配置</summary>
          <Form.Item name="locale" label="默认语言"><Input maxLength={32} placeholder="例如 zh-CN" /></Form.Item>
          <Form.Item name="tone" label="文案语气"><Input maxLength={128} /></Form.Item>
          {!structured && <Form.Item name="brief" label="创作简报"><Input.TextArea rows={2} /></Form.Item>}
          <Form.Item name="banned_words" label="附加禁词（每行一条）"><Input.TextArea rows={2} /></Form.Item>
          <Form.Item name="conflicting_terms" label="易混淆的其他商品名称或编号（每行一条）">
            <Input.TextArea rows={2} />
          </Form.Item>
        </details>
        <div className="vt-actions">
          <Button onClick={() => setOpen(false)}>取消</Button>
          <Button type="primary" htmlType="submit" loading={busy}>{current ? "保存配置" : "创建并选用"}</Button>
        </div>
      </Form>
    </Modal>
  </>;
}
