type Access = {
  url: string | null;
  expires_in: number;
  size_bytes: number;
  sha256: string;
};

const options: RequestInit = {
  cache: "no-store", credentials: "omit", redirect: "error", referrerPolicy: "no-referrer",
};
const maxBytes = 32 * 1024 * 1024;
const unavailable = "素材不可访问，请检查权限或重新登录。";
const mismatch = "素材与已确认版本不一致，请检查文件或重新入库。";

function validAccess(base: string, ticket: Access): boolean {
  if (!Number.isSafeInteger(ticket.size_bytes) || ticket.size_bytes <= 0 || ticket.size_bytes > maxBytes ||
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
    if (response.status !== 200 || Number(response.headers.get("Content-Length")) > maxBytes) {
      throw new Error();
    }
    blob = await response.blob();
  } catch {
    throw new Error("素材链接已失效或读取失败，请重新打开素材。");
  }
  if (!blob.size || blob.size > maxBytes) throw new Error(mismatch);
  if (!ticket) return blob;
  if (blob.size !== ticket.size_bytes) throw new Error(mismatch);
  const digest = await crypto.subtle.digest("SHA-256", await blob.arrayBuffer());
  const hash = Array.from(new Uint8Array(digest), n => n.toString(16).padStart(2, "0")).join("");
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
  if (data.url === null) return download(api + base + "/content", authenticated, data);
  return download(api + data.url, options, data);
}
