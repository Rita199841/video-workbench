"use client";

import { Button, Form, Input, Modal, Select } from "antd";
import { useState } from "react";

import { products } from "./host-adapter";
import { Icon } from "./Scene";
import type { Product } from "./types";

interface Props {
  busy: boolean;
  compact?: boolean;
  live?: boolean;
  create: (name: string, product: Product) => Promise<boolean>;
}

export function QuickCreateProjectModal({ busy, compact, live, create }: Props) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button
        icon={<Icon name="plus" />}
        size="middle"
        aria-label="快速新建项目"
        title="快速新建项目"
        onClick={() => setOpen(true)}
      >
        {compact ? null : "快速新建项目"}
      </Button>
      <Modal title="快速新建项目" open={open} destroyOnHidden footer={null} onCancel={() => setOpen(false)}>
        <Form layout="vertical" initialValues={{ product: "lamp" }}
          onFinish={async values => {
            if (await create(values.name, values.product)) setOpen(false);
          }}>
          <Form.Item name="name" label="项目名称" rules={[{ required: true, whitespace: true, message: "请填写项目名称" }]}>
            <Input maxLength={48} placeholder="例如，秋季桌面好物" />
          </Form.Item>
          <Form.Item name="product" label="绑定商品" extra={live ? "写入示例商品卖点与禁词。新项目预算为零，素材需自行上传。" : "带入示例卖点、禁词、素材及 ¥100.00 可用预算。"}>
            <Select options={Object.entries(products).map(([value, item]) => ({ value, label: item.name }))} />
          </Form.Item>
          <div className="vt-actions">
            <Button onClick={() => setOpen(false)}>取消</Button>
            <Button type="primary" htmlType="submit" loading={busy}>创建并选用</Button>
          </div>
        </Form>
      </Modal>
    </>
  );
}
