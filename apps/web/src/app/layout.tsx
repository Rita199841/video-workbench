import { connection } from "next/server";
import { localEntryEnabled } from "../features/video-tools/local-demo";
import { VideoToolsProvider } from "../features/video-tools/VideoToolsProvider";
import { AntdRegistry } from "@ant-design/nextjs-registry";
import type { Metadata } from "next";
import type { ReactNode } from "react";

import "antd/dist/reset.css";
import { paletteStyles } from "../features/workbench/palette";
import { themeKey } from "../features/workbench/shell";
import "./styles.css";
import "./tools/tools.css";
import "../features/workbench/workbench.css";

const toolIcon = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect width="32" height="32" rx="8" fill="#34d399"/><path d="M12 8v16l13-8z" fill="#042318"/></svg>';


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



export const metadata: Metadata = {
  title: "视频工作台",
  icons: { icon: "data:image/svg+xml," + encodeURIComponent(toolIcon) },
  description: "短视频创意与生产工作台",
};

export default async function RootLayout({ children }: { children: ReactNode }) {
  await connection();
  const online = await checkHealth();
  const apiOrigin = process.env.VIDEO_TOOLS_API_ORIGIN ?? "";
  return (
    <html lang="zh-CN" data-theme="dark" suppressHydrationWarning>
      <head>
        <style>{paletteStyles}</style>
        <script dangerouslySetInnerHTML={{ __html:
          `try{if(localStorage.getItem("${themeKey}")==="light")document.documentElement.dataset.theme="light"}catch{}`
        }}/>
      </head>
      <body data-api-status={online ? "ok" : "unavailable"}>
        <AntdRegistry>
          <VideoToolsProvider
            localDemo={localEntryEnabled(process.env.SUNSORT_LOCAL_ENTRY, apiOrigin)}
            online={online} apiOrigin={apiOrigin}
          >
            {children}
          </VideoToolsProvider>
        </AntdRegistry>
      </body>
    </html>
  );
}
