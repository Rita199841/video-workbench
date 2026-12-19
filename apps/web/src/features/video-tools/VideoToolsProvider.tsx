"use client";

import { Alert, App, Button, ConfigProvider, Skeleton, theme } from "antd";
import { HomeCoverClient } from "../../app/HomeCoverClient";
import { WorkspaceShell } from "../workbench/WorkspaceShell";
import { designTokens, palette } from "../workbench/palette";
import { canConfigure, readPreference, remember, themeKey, themeValue, type Mode, type Panel } from "../workbench/shell";
import { usePathname, useSearchParams } from "next/navigation";
import { createContext, Suspense, useContext, useEffect, useRef, useState, type ReactNode } from "react";

import { TitleWorkspace } from "../titles/TitleLibrary";
import { demoRole, switchDemoRole, type DemoRole } from "./local-demo";
import { enterDemo, type LiveSession } from "./live-host";
import { ProjectAccess, SignIn } from "./ProjectAccess";
import { QuickCreateProjectModal } from "./QuickCreateProjectModal";
import { ResultPreviewDrawer } from "./ResultPreviewDrawer";
import { activeProject, projectUrl, signOut } from "../workbench/api";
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

type Props = { localDemo?: boolean; online: boolean; apiOrigin: string; children: ReactNode };

export function VideoToolsProvider(props: Props) {
  const [session, setSession] = useState<LiveSession>();
  const [role, setRole] = useState<DemoRole>();
  const [failed, setFailed] = useState(false);
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    if (!props.localDemo || session) return;
    const view = role ?? demoRole();
    const controller = new AbortController();
    const timer = window.setTimeout(() => controller.abort(), 15000);
    let active = true;
    setFailed(false);
    enterDemo(props.apiOrigin, view, controller.signal).then(value => {
      if (active) setSession(value);
    }).catch(() => { if (active) setFailed(true); }).finally(() => window.clearTimeout(timer));
    return () => { active = false; window.clearTimeout(timer); controller.abort(); };
  }, [props.localDemo, props.apiOrigin, session, role, retry]);

  function clearSession() {
    if (props.localDemo) setRole(switchDemoRole(session?.username));
    setSession(undefined);
  }
  const pathname = usePathname();
  const [mode, setMode] = useState<Mode>("dark");
  useEffect(() => {
    const sync = () => {
      const value = themeValue(readPreference(themeKey));
      document.documentElement.dataset.theme = value;
      setMode(value);
    };
    sync();
    const listen = (e: StorageEvent) => { if (!e.key || e.key === themeKey) sync(); };
    window.addEventListener("storage", listen);
    return () => window.removeEventListener("storage", listen);
  }, []);
  function changeMode(value: Mode) {
    document.documentElement.dataset.theme = value;
    remember(themeKey, value);
    setMode(value);
  }
  if (pathname === "/tools/element-swap") return props.children;
  return (
    <ConfigProvider theme={{
      algorithm: mode === "dark" ? theme.darkAlgorithm : theme.defaultAlgorithm,
      token: designTokens(mode),
      components: {
        Button: { primaryColor: palette[mode]["brand-on"], primaryShadow: "none" },
        Select: { optionSelectedBg: palette[mode]["brand-primary-soft"] },
      },
    }}>
      <App>
        <Suspense fallback={<main className="vt-empty-wrap"><Skeleton active /></main>}>
          <HomeCoverClient home={pathname === "/"}>
            {!session
              ? props.localDemo
                ? <main className="vt-empty-wrap" role="status">
                    {failed ? <Alert type="error" title="本机演示服务暂不可用，请检查服务状态。"
                      action={<Button onClick={() => setRetry(v => v + 1)}>重试</Button>} /> : <Skeleton active />}
                  </main>
                : <SignIn origin={props.apiOrigin} online={props.online} onLogin={setSession} />
              : <ToolsShell {...props} mode={mode} changeMode={changeMode} session={session} clearSession={clearSession} />}
          </HomeCoverClient>
        </Suspense>
      </App>
    </ConfigProvider>
  );
}

function ToolsShell({ localDemo, online, children, session, clearSession, mode, changeMode }: Props & {
  mode: Mode; changeMode: (value: Mode) => void;
  session: LiveSession; clearSession: () => void;
}) {
  const pathname = usePathname();
  const params = useSearchParams();
  const tool = "viral-clone";
  const [panel, open] = useState<Panel>();
  const close = () => open(undefined);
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
    close();
    setPreviewId(undefined);
    window.history.replaceState(null, "", projectUrl(pathname, id));
  }

  async function logout() {
    if (locked.current) return;
    locked.current = true;
    setBusy(true);
    const error = await signOut(session.logout, clearSession);
    if (error) {
      setLogoutError(error);
      setBusy(false);
      locked.current = false;
    }
  }

  return (
    <WorkspaceShell localDemo={localDemo} project={project} projects={data?.projects} pathname={pathname} session={session}
      busy={busy} online={online} mode={mode} changeMode={changeMode} choose={choose} open={open} logout={logout}>
      {logoutError && <Alert type="error" role="alert" title={logoutError} showIcon
        action={<Button size="small" disabled={busy} onClick={logout}>{localDemo ? "重试切换" : "重试退出"}</Button>} />}
      {panel === "create" && <QuickCreateProjectModal live busy={busy} close={close} create={async input => {
        const created = await execute(() => host.createProject(input));
        if (created) choose(created.id);
        return Boolean(created);
      }} />}
      {project && <ProjectPanels key={project.id} {...{ project, session, busy, panel, close, execute }}/>}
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
          <p className="vt-muted">{data.projects.length ? "当前项目不可用，请打开侧栏重新选择。" : "在侧栏选择「新建项目」，或联系管理员加入已有项目。"}</p>
        </main>
      )}
    </WorkspaceShell>
  );
}

function ProjectPanels({ project, session, busy, panel, close, execute }: Pick<Context,
  "project" | "session" | "busy" | "execute"> & { panel?: Panel; close: () => void }) {
  const common = { project, session, close };
  if (panel === "titles") return <TitleWorkspace {...common} disabled={busy} execute={execute}/>;
  if (panel === "assets" || panel === "ledger")
    return <ProjectAccess {...common} section={panel} busy={busy} execute={execute}/>;
  if (panel === "configure" && canConfigure(project.role))
    return <QuickCreateProjectModal current={project} live busy={busy} close={close}
      create={async input => Boolean(await execute(() => session.updateProject(project.id, input)))} />;
  return null;
}
