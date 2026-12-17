"use client";

import { App, Badge, Button, ConfigProvider, Select, Skeleton, theme } from "antd";
import Link from "next/link";
import { usePathname, useSearchParams } from "next/navigation";
import { createContext, Suspense, useContext, useEffect, useRef, useState, type ReactNode } from "react";

import { TitleLibrary } from "../titles/TitleLibrary";
import { PublishCenter } from "../publish/PublishCenter";
import { canEdit, createMockHost, money } from "./host-adapter";
import type { LiveSession } from "./live-host";
import { ProjectAccess, SignIn } from "./ProjectAccess";
import { QuickCreateProjectModal } from "./QuickCreateProjectModal";
import { ResultPreviewDrawer } from "./ResultPreviewDrawer";
import { Icon, Scene } from "./Scene";
import type { Project, Run, Tool, VideoToolsHost, WorkspaceData } from "./types";

interface Context {
  project: Project;
  host: VideoToolsHost;
  live: boolean;
  session?: LiveSession;
  busy: boolean;
  pending?: Run;
  results: Run[];
  execute: <T>(operation: () => Promise<T>, options?: { refreshProject?: boolean }) => Promise<T | undefined>;
  preview: (run: Run) => void;
}

const ToolsContext = createContext<Context | null>(null);

export function useVideoTools() {
  const context = useContext(ToolsContext);
  if (!context) throw new Error("请先选择所属项目。");
  return context;
}

const titles = {
  "viral-clone": "爆款复刻",
  "element-swap": "元素替换",
};
const roles = { editor: "项目编辑", admin: "管理员", member: "项目成员" };
type Props = { online: boolean; apiOrigin?: string; children: ReactNode };

export function VideoToolsProvider(props: Props) {
  const [session, setSession] = useState<LiveSession>();
  return (
    <ConfigProvider
      theme={{
        algorithm: theme.darkAlgorithm,
        token: {
          colorPrimary: "#3B82F6",
          colorBgBase: "#0B0D12",
          colorBgContainer: "#13161F",
          colorBgElevated: "#1A1F2C",
          colorBorder: "#343D52",
          colorBorderSecondary: "#242A38",
          colorText: "#F3F5F9",
          colorTextSecondary: "#9CA3B5",
          colorSuccess: "#22C55E",
          colorWarning: "#F59E0B",
          colorError: "#EF4444",
          fontFamily: "inherit",
          borderRadius: 10,
          controlHeight: 34,
        },
      }}
    >
      <App>
        <Suspense fallback={<main className="vt-empty-wrap"><Skeleton active /></main>}>
          {props.apiOrigin && !session
            ? <SignIn origin={props.apiOrigin} onLogin={setSession} />
            : <ToolsShell {...props} session={session} clearSession={() => setSession(undefined)} />}
        </Suspense>
      </App>
    </ConfigProvider>
  );
}

function ToolsShell({ online, children, session, clearSession }: Props & {
  session?: LiveSession; clearSession: () => void;
}) {
  const pathname = usePathname();
  const params = useSearchParams();
  const tool: Tool = pathname.endsWith("/element-swap") ? "element-swap" : "viral-clone";
  const projectId = params.get("projectId");
  const [host] = useState(() => session?.host ?? createMockHost());
  const [loadError, setLoadError] = useState(false);
  const [data, setData] = useState<WorkspaceData>();
  const [busy, setBusy] = useState(false);
  const locked = useRef(false);
  const [previewId, setPreviewId] = useState<string>();
  const { message } = App.useApp();

  useEffect(() => {
    host.load().then(setData).catch(() => setLoadError(true));
  }, [host, message]);

  async function execute<T,>(operation: () => Promise<T>, { refreshProject = true } = {}) {
    if (locked.current) return;
    locked.current = true;
    setBusy(true);
    try {
      const result = await operation();
      if (!refreshProject) return result;
      try {
        setData(await host.load());
      } catch {
        message.warning("操作已完成，列表刷新失败。请重新加载，避免重复提交。");
        setLoadError(true);
      }
      return result;
    } catch (error) {
      message.error(error instanceof Error ? error.message : "操作失败，请重试。");
    } finally {
      locked.current = false;
      setBusy(false);
    }
  }

  const project = data?.projects.find(item => item.id === projectId);
  const runs = data?.runs.filter(run => run.input.projectId === project?.id && run.input.tool === tool) ?? [];
  const pending = runs.find(run => run.status === "waiting_review");
  const results = runs.filter(run => run.status === "completed");
  const current = results.find(run => run.id === previewId);
  const query = project ? "?" + new URLSearchParams({ projectId: project.id }) : "";

  function choose(id: string) {
    setPreviewId(undefined);
    window.history.replaceState(null, "", pathname + "?" + new URLSearchParams({ projectId: id }));
  }

  return (
    <div className="vt">
      <header className="vt-studio-header">
        <div className="vt-studio-left vt-inline">
          <Link href="/" className="vt-back-btn"><Icon name="back" />首页</Link>
          <nav className="vt-seg" aria-label="视频工具">
            {(["viral-clone", "element-swap"] as const).map(key =>
              <Link key={key} href={"/tools/" + key + query} aria-current={key === tool ? "page" : undefined}
                onClick={() => setPreviewId(undefined)}>
                <Icon name={key === "viral-clone" ? "clone" : "swap"} />{titles[key]}
              </Link>)}
          </nav>
          <div className="vt-inline">
            <Select
              id="vt-project"
              aria-label="所属项目"
              className="vt-project-select"
              placeholder="必选所属项目 *"
              value={project?.id}
              loading={!data}
              disabled={busy}
              onChange={choose}
              options={data?.projects.map(item => ({ value: item.id, label: item.name }))}
            />
            <QuickCreateProjectModal live={!!session} busy={busy} compact create={async data => {
              const created = await execute(() => host.createProject(data));
              if (created) choose(created.id);
              return Boolean(created);
            }} />
          </div>
        </div>

        <div className="vt-studio-right vt-inline">
          {session && <>
            <span className="vt-pill">已登录 · {session.username}</span>
            {project && canEdit(project.role) && <QuickCreateProjectModal key={"config-" + project.id}
              current={project} live busy={busy} create={async data =>
                Boolean(await execute(() => session.updateProject(project.id, data)))} />}
            {project && <ProjectAccess key={project.id} project={project} session={session}
              busy={busy} execute={execute} />}
            {project && <TitleLibrary key={"titles-" + project.id} project={project} session={session} disabled={busy} execute={execute} />}
            {project && <PublishCenter key={"publish-" + project.id} project={project} session={session} disabled={busy} />}
            <Button size="small" disabled={busy} onClick={async () => {
              try { await session.logout(); }
              catch { message.warning("已清除本机登录，服务端会话可能尚未失效。"); }
              finally { clearSession(); }
            }}>退出登录</Button>
          </>}
          {project && (
            <>
              <span className="vt-pill">{roles[project.role]}</span>
              <span className="vt-pill">余额 <b className="vt-money">{money(project.availableCents)}</b></span>
              {results.length > 0 && (
                <Button size="small" type="primary" ghost onClick={() => setPreviewId(results[0].id)}>
                  成片与第 3 秒返修 ({results.length})
                </Button>
              )}
            </>
          )}
          <span className="vt-pill">
            <Badge status={online ? "success" : "error"} text={online ? "API 已连接" : "API 暂不可达"} />
          </span>
        </div>
      </header>

      {loadError ? (
        <main className="vt-empty-wrap" role="alert">项目加载失败，请检查服务或重新登录。</main>
      ) : !data ? (
        <main className="vt-empty-wrap"><Skeleton active /></main>
      ) : project ? (
        <ToolsContext.Provider key={tool + project.id} value={{
          project, host, live: !!session, session, execute, busy, pending, results, preview: run => setPreviewId(run.id),
        }}>
          <main className="vt-workspace">{children}</main>
          {current && <ResultPreviewDrawer key={current.id} run={current} onClose={() => setPreviewId(undefined)} />}
        </ToolsContext.Provider>
      ) : (
        <main className="vt-empty-wrap">
          <div className="vt-row">
            <div className="vt-inline">
              <Icon name="folder" />
              <h2>选择所属项目开始{titles[tool]}</h2>
              <span className="vt-pill primary">{tool === "viral-clone" ? "Hypit · SVML 复刻" : "开源 Wan + Hypit 总装"}</span>
            </div>
            <span className="vt-muted">选定项目后将自动锁定商品卖点、红线禁词与已授权素材池</span>
          </div>
          {(projectId || params.has("refAssetId")) && (
            <p className="vt-danger" role="alert">缺少有效的所属项目，请重新选择并核对参考素材。</p>
          )}
          <div className="vt-choices">
            {data.projects.map(item => (
              <button type="button" key={item.id} className="vt-choice" onClick={() => choose(item.id)}>
                <div className="vt-cover"><Scene product={item.product} /></div>
                <div className="vt-choice-body">
                  <div>
                    <h3>{item.name}</h3>
                    <span className="vt-muted">{item.claims.join(" · ")}</span>
                  </div>
                  <span className="vt-pill primary">进入工作台 →</span>
                </div>
              </button>
            ))}
          </div>
        </main>
      )}
    </div>
  );
}
