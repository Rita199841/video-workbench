import { Badge, Card, Tag } from "antd";
import { connection } from "next/server";

async function apiIsReachable(): Promise<boolean> {
  const baseUrl = process.env.API_BASE_URL ?? "http://127.0.0.1:8000";

  try {
    const response = await fetch(new URL("/api/v1/health", baseUrl), {
      cache: "no-store",
      signal: AbortSignal.timeout(3000),
    });
    if (!response.ok) return false;

    const health = await response.json();
    return health?.status === "ok" && health.service === "video-workbench-api";
  } catch {
    return false;
  }
}

export default async function HomePage() {
  await connection();
  const online = await apiIsReachable();

  return (
    <>
      <header className="topbar">
        <div className="frame topbar-inner">
          <span className="brand">video-workbench</span>
          <span data-api-status={online ? "ok" : "unavailable"}>
            <Badge
              status={online ? "success" : "error"}
              text={online ? "API 已连接" : "API 暂不可达"}
            />
          </span>
        </div>
      </header>
      <main className="frame workspace">
        <h1>视频工作台</h1>
        <section aria-labelledby="projects-title">
          <h2 id="projects-title">项目</h2>
          <Card className="project">
            <div className="project-heading">
              <h3>便携台灯商品演示</h3>
              <Tag>示例</Tag>
            </div>
            <dl className="project-details">
              <div><dt>内容形式</dt><dd>产品演示</dd></div>
              <div><dt>制作方式</dt><dd>本地混剪</dd></div>
              <div><dt>目标规格</dt><dd>15 秒 · 9∶16</dd></div>
            </dl>
          </Card>
        </section>
        <section aria-labelledby="tools-title" style={{ marginTop: 32 }}>
          <h2 id="tools-title">AI 视频工具（轨 B）</h2>
          <div style={{ display: "flex", gap: 24, flexWrap: "wrap" }}>
            <a href="/tools/viral-clone">爆款视频复刻 · Hypit →</a>
            <a href="/tools/element-swap">镜头级元素替换 · Wan + Hypit →</a>
          </div>
        </section>
        {!online && (
          <p className="status-help">
            启动 FastAPI 后刷新页面。<a href="/">重新检查</a>
          </p>
        )}
      </main>
    </>
  );
}
