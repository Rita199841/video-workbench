"use client";

import { Alert, App, Button, ConfigProvider, Select, Skeleton, theme } from "antd";
import Link from "next/link";
import { usePathname, useSearchParams } from "next/navigation";
import { createContext, Suspense, useContext, useEffect, useRef, useState, type ReactNode } from "react";

import { TitleLibrary } from "../titles/TitleLibrary";
import { PublishCenter } from "../publish/PublishCenter";
import { canEdit, money } from "./host-adapter";
import type { LiveSession } from "./live-host";
import { ProjectAccess, SignIn } from "./ProjectAccess";
import { QuickCreateProjectModal } from "./QuickCreateProjectModal";
import { ResultPreviewDrawer } from "./ResultPreviewDrawer";
import { activeProject, navigation, projectUrl, signOut } from "../workbench/api";
import type { Project, Run, VideoToolsHost, WorkspaceData } from "./types";

interface Context {
  project: Project;
  host: VideoToolsHost;
  live: boolean;
  session: LiveSession;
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

const roles = { editor: "项目编辑", admin: "管理员", member: "项目成员" };
type Props = { online: boolean; apiOrigin: string; children: ReactNode };

export function VideoToolsProvider(props: Props) {
  const [session, setSession] = useState<LiveSession>();
  const pathname = usePathname();
  if (pathname === "/tools/element-swap") return props.children;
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
          {!session
            ? <SignIn origin={props.apiOrigin} online={props.online} onLogin={setSession} />
            : <ToolsShell {...props} session={session} clearSession={() => setSession(undefined)} />}
        </Suspense>
      </App>
    </ConfigProvider>
  );
}

function ToolsShell({ online, children, session, clearSession }: Props & {
  session: LiveSession; clearSession: () => void;
}) {
  const pathname = usePathname();
  const params = useSearchParams();
  const tool = "viral-clone";
  const [logoutError, setLogoutError] = useState("");
  const projectId = params.get("projectId");
  const host = session.host;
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
        setLoadError(false);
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

  const project = data && activeProject(data.projects, projectId, params.has("refAssetId"));
  const runs = data?.runs.filter(run => run.input.projectId === project?.id && run.input.tool === tool) ?? [];
  const pending = runs.find(run => run.status === "waiting_review");
  const results = runs.filter(run => run.status === "completed");
  const current = results.find(run => run.id === previewId);


  function choose(id: string) {
    setPreviewId(undefined);
    window.history.replaceState(null, "", projectUrl(pathname, id));
  }

  return (
    <div className="vt">
      <header className="wb-bar">
        <div className="wb-inner wb-row">
          <div className="wb-group">
            <Link className="wb-logo" href={project ? projectUrl("/", project.id) : "/"}><i />视频工作台</Link>
            <span className="wb-divider" />
            <Select id="vt-project" aria-label="所属项目" className="wb-selector" placeholder="选择项目"
              value={project?.id} loading={!data} disabled={busy} onChange={choose}
              options={data?.projects.map(item => ({ value: item.id, label: item.name }))} />
            <QuickCreateProjectModal live busy={busy} compact create={async data => {
              const created = await execute(() => host.createProject(data));
              if (created) choose(created.id);
              return Boolean(created);
            }} />
          </div>
          <div className="wb-group">
            {project && <><span className="wb-muted">可用预算 <strong>{money(project.availableCents)}</strong></span>
            <span className="wb-divider" /></>}
            <span className="wb-person" title={online ? "API 已连接" : "API 暂不可达"}>
              <i className={online ? "ok" : ""} />{session.username}
            </span>
            {project && <span className="wb-tag">{roles[project.role]}</span>}
            <Button type="text" size="small" disabled={busy} onClick={async () => {
              if (locked.current) return;
              locked.current = true;
              setBusy(true);
              const error = await signOut(session.logout, clearSession);
              if (error) { setLogoutError(error); setBusy(false); locked.current = false; }
            }}>退出登录</Button>
          </div>
        </div>
        {project && <div className="wb-inner wb-row wb-tabs" key={project.id}>
          <nav aria-label="工作区">
            {navigation.map(([path, name]) => <Link key={path} aria-current={pathname === path ? "page" : undefined}
              href={projectUrl(path, project.id)}>{name}</Link>)}
            <TitleLibrary project={project} session={session} disabled={busy} execute={execute} />
            <PublishCenter project={project} session={session} disabled={busy} />
          </nav>
          <div className="wb-group">
            <ProjectAccess project={project} session={session} busy={busy} execute={execute} />
            {canEdit(project.role) && <QuickCreateProjectModal current={project} live busy={busy}
              create={async data => Boolean(await execute(() => session.updateProject(project.id, data)))} />}
          </div>
        </div>}
      </header>
      {logoutError && <Alert type="error" role="alert" title={logoutError} showIcon />}

      {loadError ? (
        <main className="vt-empty-wrap" role="alert">项目加载失败，请检查服务或重新登录。<Button disabled={busy} onClick={()=>execute(async()=>true)}>重试</Button></main>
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
          <h2>{data.projects.length ? "请选择所属项目" : "创建第一个项目"}</h2>
          <p className="vt-muted">{data.projects.length ? "当前项目不可用，请从顶栏重新选择。" : "点击顶栏的 + 新建项目，或联系管理员加入已有项目。"}</p>
        </main>
      )}
    </div>
  );
}
