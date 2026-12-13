import { connection } from "next/server";
import type { ReactNode } from "react";

import { VideoToolsProvider } from "../../features/video-tools/VideoToolsProvider";
import "./tools.css";

const toolIcon = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect width="32" height="32" rx="8" fill="#3b82f6"/><path d="M12 8v16l13-8z" fill="white"/></svg>';

export const metadata = { icons: { icon: "data:image/svg+xml," + encodeURIComponent(toolIcon) } };

async function checkHealth() {
  try {
    const url = new URL("/api/v1/health", process.env.API_BASE_URL ?? "http://127.0.0.1:8000");
    const response = await fetch(url, { cache: "no-store", signal: AbortSignal.timeout(3000) });
    if (!response.ok) return false;
    const health = await response.json();
    return health?.status === "ok" && health.service === "video-workbench-api";
  } catch {
    return false;
  }
}

export default async function ToolsLayout({ children }: { children: ReactNode }) {
  await connection();
  return <VideoToolsProvider online={await checkHealth()} apiOrigin={process.env.VIDEO_TOOLS_API_ORIGIN}>{children}</VideoToolsProvider>;
}
