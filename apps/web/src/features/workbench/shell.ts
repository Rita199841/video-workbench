import type { Role } from "../video-tools/types";
import type { Run, Workbench } from "./api";

export function readPreference(key: string) {
  try { return window.localStorage.getItem(key); } catch { return null; }
}
export function remember(key: string, value: string) {
  // A blocked storage area must not prevent in-memory changes.
  try { window.localStorage.setItem(key, value); } catch {}
}

export function railKey(path: string) {
  return "video-workbench.sidebar." +
    (path === "/studio" || path === "/tools/viral-clone" || path === "/tools/local-mix" ? "production" : "general");
}
export function isCompact(path: string, preference: string | null) {
  if (preference === "expanded" || preference === "compact") return preference === "compact";
  return railKey(path).endsWith(".production");
}

export type Panel = "create" | "configure" | "assets" | "ledger" | "titles";
export function canConfigure(role?: Role) {
  return role === "admin" || role === "editor";
}

// The runs endpoint returns one page. Do not omit older pending decisions or
// double-count a task if a new run was inserted while reading the next page.
export async function waitingCount(api: Pick<Workbench, "list">, signal: AbortSignal) {
  const seen = new Map<string, Run["status"]>();
  for (let offset = 0; ; offset += 50) {
    signal.throwIfAborted();
    const rows = await api.list(offset, signal);
    const before = seen.size;
    for (const row of rows) if (!seen.has(row.id)) seen.set(row.id, row.status);
    if (rows.length && seen.size === before) throw Error("无法读取下一页运行记录。");
    if (rows.length < 50) break;
  }
  return [...seen.values()].filter(status => status === "waiting_gate").length;
}
