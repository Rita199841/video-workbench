"use client";

import { Drawer, Select, Tooltip } from "antd";
import Link from "next/link";
import { useEffect, useState, type ReactNode } from "react";
import { money } from "../video-tools/host-adapter";
import type { LiveSession } from "../video-tools/live-host";
import type { Project } from "../video-tools/types";
import { projectUrl, routeGroups } from "./api";
import { canConfigure, isCompact, nextTheme, railKey, readPreference, remember,
  resources, waitingCount, type Mode, type Panel } from "./shell";
import { SunsortBrand } from "../video-tools/SunsortBrand";
import { ShellIcon } from "./ShellIcon";
import "./shell.css";

const roles = { editor: "项目编辑", admin: "管理员", member: "项目成员" };

type Props = {
  localDemo?: boolean;
  project?: Project;
  projects?: Project[];
  session: LiveSession;
  pathname: string;
  online: boolean;
  busy: boolean;
  mode: Mode;
  changeMode: (mode: Mode) => void;
  choose: (id: string) => void;
  open: (panel: Panel) => void;
  logout: () => void;
  children: ReactNode;
};

function useWaiting(session: LiveSession, project?: Project) {
  const [record, set] = useState<{ pid: string; count: number }>();
  useEffect(() => {
    if (!project) return;
    const pid = project.id;
    const api = session.workbench(pid);
    const controller = new AbortController();
    let loading = false;
    async function refresh() {
      if (loading || document.hidden) return;
      loading = true;
      try {
        const count = await waitingCount(api, controller.signal);
        if (!controller.signal.aborted) set({ pid, count });
      } catch {
        // A missing response cannot establish a zero count.
        if (!controller.signal.aborted) set(undefined);
      } finally { loading = false; }
    }
    void refresh();
    const interval = window.setInterval(refresh, 60_000);
    document.addEventListener("visibilitychange", refresh);
    return () => {
      controller.abort();
      window.clearInterval(interval);
      document.removeEventListener("visibilitychange", refresh);
    };
  }, [session, project]);
  return record && record.pid === project?.id ? record.count : 0;
}

export function WorkspaceShell({ localDemo, project, projects, session, pathname, busy, online, choose,
  open, logout, mode, changeMode, children }: Props) {
  const [mobile, setMobile] = useState(false);
  const [drawer, show] = useState(false);
  const [preferences, setPreferences] = useState<Record<string, string | null>>({});
  const key = railKey(pathname);
  const compact = !mobile && isCompact(pathname, preferences[key]);
  const pending = useWaiting(session, project);
  const group = routeGroups.find(g => g.items.some(([url]) => url === pathname));
  const page = pathname === "/analytics" ? "数据复盘" : pathname === "/publish" ? "发布中心" : group?.items.find(([url]) => url === pathname)?.[1];
  const role = project && roles[project.role];
  const viewer = session.username === "demo_viewer";
  const changeView = viewer ? "切换到管理员" : "切换到只读";

  useEffect(() => {
    const viewport = window.matchMedia("(width < 768px)");
    function resize() { setMobile(viewport.matches); show(false); }
    resize();
    viewport.addEventListener("change", resize);
    return () => viewport.removeEventListener("change", resize);
  }, []);

  useEffect(() => {
    const value = readPreference(key);
    setPreferences(prev => ({ ...prev, [key]: value }));
  }, [key]);

  function toggle() {
    if (mobile) return show(true);
    const value = compact ? "expanded" : "compact";
    remember(key, value);
    setPreferences(prev => ({ ...prev, [key]: value }));
  }
  function panel(id: Panel) { show(false); open(id); }
  const tip = (label: string, node: ReactNode) =>
    <Tooltip title={compact ? label : null} placement="right" mouseEnterDelay={0.25}>{node}</Tooltip>;
  const sidebar = <aside className="ws-sidebar" id="workspace-sidebar" aria-label="工作台导览">
    <div className="ws-head">
      <Link className="ws-sunsort" aria-label="SUNSORT 视频工作台" href={project ? projectUrl("/", project.id) : "/"}
        onClick={() => show(false)}>
        <SunsortBrand compact={compact} />
      </Link>
      {mobile && <button type="button" className="ws-icon" aria-label="关闭菜单" onClick={() => show(false)}>
        <ShellIcon name="close"/></button>}
    </div>
    <div className="ws-project">
      <div className="ws-picker" title={project?.name}>
        <Select aria-label="所属项目" id="vt-project" value={project?.id} placeholder="选择项目"
          loading={!projects} disabled={busy} popupMatchSelectWidth={compact ? 248 : true}
          options={projects?.map(p => ({ label: p.name, value: p.id }))}
          onChange={id => { choose(id); show(false); }} />
        {compact && <ShellIcon name="project"/>}
      </div>
      {projects && (!project || canConfigure(project.role)) && tip("新建项目", <button className="ws-new" type="button" disabled={busy} aria-label="新建项目"
        onClick={() => panel("create")}><ShellIcon name="plus"/><span>新建项目</span></button>)}
    </div>
    <nav aria-label="工作区">
      {project && routeGroups.map(g => <section key={g.name} aria-label={g.name}>
        <h2>{g.name}</h2>
        {g.items.map(([url, label, icon]) => {
          const badge = icon === "agent" && pending > 0;
          return <div key={url}>{tip(label, <Link className="ws-item" href={projectUrl(url, project.id)}
            aria-label={label} aria-description={badge ? pending + " 项待处理" : undefined} aria-current={url === pathname ? "page" : undefined}
            onClick={() => show(false)}>
            <ShellIcon name={icon}/><span>{label}</span>
            {badge && <b className="ws-count" title={pending + " 项待处理"}>{pending}</b>}
          </Link>)}</div>;
        })}
      </section>)}
      {project && resources.map(g => <section key={g.name} aria-label={g.name}>
        <h2>{g.name}</h2>
        {g.items.map(item => "status" in item ?
          <div key={item.id}>{tip(item.label + " · " + item.status,
            <span className="ws-item ws-placeholder" aria-disabled="true" aria-label={item.label + " " + item.status}>
              <ShellIcon name={item.id}/><span>{item.label}</span><small>{item.status}</small>
            </span>)}</div> :
          item.id === "publish" || item.id === "analytics" ? <div key={item.id}>{tip(item.label,
            <Link className="ws-item" href={item.id === "publish" ? projectUrl("/publish",project.id) : projectUrl("/analytics",project.id)} onClick={()=>show(false)}
              aria-current={pathname==="/"+item.id?"page":undefined} aria-label={item.label}>
              <ShellIcon name={item.id}/><span>{item.label}</span>
            </Link>)}</div> :
          <div key={item.id}>{tip(item.label,
            <button className="ws-item" type="button" disabled={busy} aria-label={item.label}
              onClick={() => panel(item.id)}><ShellIcon name={item.id}/><span>{item.label}</span></button>)}</div>
        )}
      </section>)}
    </nav>
    <div className="ws-foot">
      {compact ? tip(mode === "dark" ? "切换白色" : "切换暗黑",
        <button className="ws-icon" type="button" aria-label={mode === "dark" ? "切换白色" : "切换暗黑"}
          onClick={() => changeMode(nextTheme(mode))}><ShellIcon name={mode === "dark" ? "sun" : "moon"}/></button>) :
        <div className="ws-modes" role="group" aria-label="界面风格">
          {(["dark","light"] as const).map(m => <button key={m} type="button" aria-pressed={mode === m}
            onClick={() => changeMode(m)}><ShellIcon name={m === "dark" ? "moon" : "sun"}/>
            {m === "dark" ? "暗黑" : "白色"}</button>)}
        </div>}
      {canConfigure(project?.role) && tip("项目配置",
        <button type="button" className="ws-item" aria-label="项目配置" disabled={busy} onClick={() => panel("configure")}>
          <ShellIcon name="configure"/><span>项目配置</span>
        </button>)}
      {localDemo ? <div className="ws-account">
        <div className="ws-user"><strong>{viewer ? "只读视角" : "管理员视角"}</strong><span>本机演示</span></div>
        {tip(changeView, <button type="button" className={compact ? "ws-icon" : "ws-icon ws-demo-switch"}
          aria-label={changeView} disabled={busy} onClick={() => { show(false); logout(); }}>
          <ShellIcon name="switchView"/>{!compact && (viewer ? "管理员" : "只读")}
        </button>)}
      </div> : <div className="ws-account">
        {tip(session.username + (role ? " · " + role : ""), <div className="ws-avatar" aria-hidden>{session.username.slice(0,1).toUpperCase()}</div>)}
        <div className="ws-user"><strong title={session.username}>{session.username}</strong>
          {role && <span>{role}</span>}</div>
        <Tooltip title="退出登录"><button type="button" aria-label="退出登录" className="ws-icon"
          disabled={busy} onClick={() => { show(false); logout(); }}><ShellIcon name="logout"/></button></Tooltip>
      </div>}
    </div>
  </aside>;

  return <div className="vt ws-frame" data-compact={compact}>
    {mobile ? <Drawer title="工作台导览" placement="left" destroyOnHidden open={drawer} onClose={() => show(false)}
      size={280} closable={false} rootClassName="ws-drawer"
      styles={{ header: { display: "none" }, body: { padding: 0 } }}>{sidebar}</Drawer> : sidebar}
    <div className="ws-main">
      <header className="ws-bar">
        <button className="ws-icon" type="button" aria-expanded={mobile ? drawer : !compact}
          aria-label={mobile ? "打开菜单" : compact ? "展开侧栏" : "折叠侧栏"} onClick={toggle}>
          <ShellIcon name={mobile ? "menu" : compact ? "expand" : "collapse"}/>
        </button>
        <div className="ws-crumb"><span>{pathname === "/publish" || pathname === "/analytics" ? "发布与度量" : group?.name}</span><b>{page}</b></div>
        <div className="ws-status">
          {project && <span className="ws-budget"><ShellIcon name="ledger"/><span>可用预算</span>
            <b>{money(project.availableCents)}</b></span>}
          <span className="ws-online" data-online={online} title={online ? "API 已连接" : "API 暂不可达"}>
            <i/>{online ? "在线" : "离线"}</span>
        </div>
      </header>
      {children}
    </div>
  </div>;
}
