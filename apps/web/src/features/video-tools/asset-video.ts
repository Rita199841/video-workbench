import { sha256 } from "@noble/hashes/sha2.js";

// Hash one slice at a time. Keep the underlying media in browser-managed Blob storage.
export async function blobSHA256(blob: Blob): Promise<string> {
  const hash = sha256.create();
  const chunk = 1024 * 1024;
  for (let start = 0; start < blob.size; start += chunk) {
    hash.update(new Uint8Array(await blob.slice(start, start + chunk).arrayBuffer()));
  }
  return Array.from(hash.digest(), n => n.toString(16).padStart(2, "0")).join("");
}

type Access = {
  proxy?: boolean;
  url: string | null;
  expires_in: number;
  size_bytes: number;
  sha256: string;
};

const options: RequestInit = {
  cache: "no-store", credentials: "omit", redirect: "error", referrerPolicy: "no-referrer",
};
const unavailable = "素材不可访问，请检查权限或重新登录。";
const mismatch = "素材与已确认版本不一致，请检查文件或重新入库。";

function validAccess(base: string, ticket: Access): boolean {
  if (!Number.isSafeInteger(ticket.size_bytes) || ticket.size_bytes <= 0 || (ticket.proxy !== undefined && typeof ticket.proxy !== "boolean") ||
      typeof ticket.sha256 !== "string" || !/^[a-f0-9]{64}$/.test(ticket.sha256)) return false;
  if (ticket.url === null) return ticket.expires_in === 0;

  const prefix = base + "/media?";
  if (!Number.isSafeInteger(ticket.expires_in) || ticket.expires_in <= 0 || ticket.expires_in > 300 ||
      typeof ticket.url !== "string" || !ticket.url.startsWith(prefix) || /[\s#\\]/.test(ticket.url)) return false;

  // The server checks the signature and absolute deadline with its own clock.
  const params = new URLSearchParams(ticket.url.slice(prefix.length));
  return params.size === 3 && /^[a-f0-9]{32}$/.test(params.get("uid") ?? "") &&
    /^[0-9]{10}$/.test(params.get("exp") ?? "") && /^[a-f0-9]{64}$/.test(params.get("sig") ?? "");
}

async function download(url: string, init: RequestInit, ticket?: Access): Promise<Blob> {
  if (ticket && !globalThis.crypto?.subtle) throw new Error("请使用 HTTPS 或 localhost 校验素材。");

  // Network failures can contain the signed URL. Never surface it in an error.
  let blob: Blob;
  try {
    const response = await fetch(url, init);
    if (response.status !== 200 || (ticket && Number(response.headers.get("Content-Length")) > ticket.size_bytes)) {
      throw new Error();
    }
    blob = await response.blob();
  } catch {
    throw new Error("素材链接已失效或读取失败，请重新打开素材。");
  }
  if (!blob.size) throw new Error(mismatch);
  if (!ticket) return blob;
  if (blob.size !== ticket.size_bytes) throw new Error(mismatch);
  const hash = await blobSHA256(blob);
  if (hash !== ticket.sha256) throw new Error(mismatch);
  return blob;
}

export async function fetchAssetVideo(origin: string, versionId: string, token: string): Promise<Blob> {
  if (!/^[a-zA-Z0-9_-]+$/.test(versionId)) throw new Error(unavailable);
  const base = "/api/v1/asset-versions/" + versionId;
  const api = origin.replace(/\/+$/, "");
  const authenticated = { ...options, headers: { Authorization: "Bearer " + token } };
  const response = await fetch(api + base + "/access", authenticated).catch(() => {
    throw new Error(unavailable);
  });
  const data = await response.json().catch(() => null);

  // Legacy FastAPI has no access route. Project-specific denials must never trigger a fallback.
  if (response.status === 404 && data?.detail === "Not Found") {
    return download(api + base + "/content", authenticated);
  }
  if (response.status !== 200 || !data || !validAccess(base, data)) throw new Error(unavailable);
  if (data.url === null) return download(api + base + (data.proxy ? "/content?preview=true" : "/content"), authenticated, data);
  return download(api + data.url, options, data);
}

// Prompt during the click, before the API verifies and stages a potentially multi-GiB ZIP.
export async function saveZip(name: string, fetchZip: () => Promise<Response>, preferDisk = true) {
  const browser = window as Window & {
    showSaveFilePicker?: (options: { suggestedName: string }) => Promise<FileSystemFileHandle>;
  };
  const target = preferDisk && browser.showSaveFilePicker && navigator.userActivation?.isActive
    ? await browser.showSaveFilePicker({ suggestedName: name }) : null;
  const response = await fetchZip();
  const size = Number(response.headers.get("Content-Length"));
  if (response.status !== 200 || !response.body || !Number.isSafeInteger(size) || size <= 0) {
    throw new Error("压缩包大小异常。");
  }
  if (target) {
    let received = 0;
    const checked = new TransformStream<Uint8Array, Uint8Array>({
      transform(chunk, controller) {
        received += chunk.byteLength;
        if (received > size) throw new Error("压缩包大小异常。");
        controller.enqueue(chunk);
      },
      flush() {
        if (received !== size) throw new Error("压缩包下载不完整。");
      },
    });
    await response.body.pipeThrough(checked).pipeTo(await target.createWritable());
    return;
  }
  const blob = await response.blob();
  if (blob.size !== size) throw new Error("压缩包下载不完整。");
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 30000);
}
