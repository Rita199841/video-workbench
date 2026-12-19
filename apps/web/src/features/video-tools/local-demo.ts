export type DemoRole = "admin" | "viewer";
const key = "sunsort.offline.view";

export function localEntryEnabled(flag?: string, apiOrigin?: string) {
  return flag === "1" && apiOrigin === "http://127.0.0.1:8010";
}

// The tab only remembers a display preference. Server-side login supplies all permissions.
export function demoRole(): DemoRole {
  try { return sessionStorage.getItem(key) === "viewer" ? "viewer" : "admin"; }
  catch { return "admin"; }
}

export function switchDemoRole(username?: string): DemoRole {
  const next = username === "demo_admin" ? "viewer" : "admin";
  try { sessionStorage.setItem(key, next); } catch { /* keep in component state */ }
  return next;
}
