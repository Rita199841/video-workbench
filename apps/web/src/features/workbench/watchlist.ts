"use client";

import { App } from "antd";
import { useEffect, useRef, useState } from "react";
import { useVideoTools } from "../video-tools/VideoToolsProvider";

export { sites } from "./daily";

export interface Watchlist {
  site: string;
  categories: string[];
  creators: {handle: string; note?: string | null}[];
}

const clean = (handle: string) => handle.trim().replace(/^@/, "").trim();

export function useWatchlist() {
  const { project, session } = useVideoTools();
  const { message } = App.useApp();
  const path = "/projects/" + encodeURIComponent(project.id) + "/watchlist";
  const [list, set] = useState<Watchlist>();
  const [busy, pending] = useState(false);
  const [error, fail] = useState("");
  const [tick, refresh] = useState(0);
  const active = useRef<AbortController | null>(null);
  const saving = useRef(false);

  useEffect(() => {
    const ctrl = new AbortController();
    active.current = ctrl;
    set(undefined);
    fail("");
    session.call<Watchlist>(path, {signal:ctrl.signal})
      .then(data => { if (!ctrl.signal.aborted) set(data); })
      .catch(e => { if (!ctrl.signal.aborted) fail(e.message || "监控池读取失败"); });
    return () => ctrl.abort();
  }, [session, path, tick]);

  function watched(handle: string) {
    const key = clean(handle).toLowerCase();
    return !!list?.creators.some(c => clean(c.handle).toLowerCase() === key);
  }

  async function save(next: Watchlist) {
    const signal = active.current?.signal;
    if (!list || !signal || signal.aborted || saving.current || project.role === "member") return false;
    saving.current = true;
    fail(""); pending(true);
    try {
      const data = await session.call<Watchlist>(path, {
        signal, method:"PUT", headers:{"Content-Type":"application/json"}, body:JSON.stringify({...next, previous:list}),
      });
      if (signal.aborted) return false;
      set(data);
      return true;
    } catch (e) {
      if (!signal.aborted) fail(e instanceof Error ? e.message : "监控池未保存，请刷新后重试。");
      return false;
    } finally {
      saving.current = false;
      if (!signal.aborted) pending(false);
    }
  }

  async function follow(value: string) {
    const handle = clean(value);
    if (!handle || !list || watched(handle) || project.role === "member") return;
    if (list.creators.length >= 30) {
      message.warning("达人监控池已满，请先移除一位达人。");
      return;
    }
    if (await save({...list, creators:[...list.creators, {handle}]})) message.success("已监控 @" + handle);
  }

  return {list, busy, error, watched, save, follow, reload:() => refresh(n => n+1)};
}
