import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { test } from "node:test";
import { blobSHA256, fetchAssetVideo, saveZip } from "../src/features/video-tools/asset-video.ts";

const api = "https://workbench.example.org";
const version = "93a6cb08-f208-4340-8990-bdaf859b45a0";
const base = api + "/api/v1/asset-versions/" + version;
const token = "session-test-only";
const bytes = "synthetic video fixture";
const query = "?uid=" + "b".repeat(32) + "&exp=1999999999&sig=" + "a".repeat(64);
const ticket = {
  url: "/api/v1/asset-versions/" + version + "/media" + query,
  expires_in: 300,
  size_bytes: bytes.length,
  sha256: createHash("sha256").update(bytes).digest("hex"),
};
const video = () => new Response(bytes, { headers: { "Content-Type": "video/mp4" } });

function transport(t, responses) {
  const calls = [];
  t.mock.method(globalThis, "fetch", async (url, init) => {
    calls.push({ url, ...init });
    const next = responses.shift();
    if (next instanceof Error) throw next;
    return next;
  });
  return calls;
}

test("obtain a fresh signed URL for each read and verify the original bytes without forwarding credentials", async t => {
  const renewed = { ...ticket, url: ticket.url.replace(/a{64}$/, "c".repeat(64)) };
  const calls = transport(t, [Response.json(ticket), video(), Response.json(renewed), video()]);
  for (const access of [ticket, renewed]) {
    const blob = await fetchAssetVideo(api + "/", version, token);
    assert.equal(await blob.text(), bytes);
    const [request, media] = calls.splice(0, 2);
    assert.equal(request.url, base + "/access");
    assert.equal(request.headers.Authorization, "Bearer " + token);
    assert.equal(media.url, api + access.url);
    assert.equal(media.headers, undefined);
    for (const call of [request, media]) {
      assert.equal(call.credentials, "omit");
      assert.equal(call.redirect, "error");
      assert.equal(call.cache, "no-store");
      assert.equal(call.referrerPolicy, "no-referrer");
    }
  }
});

test("the authenticated content route supports unsigned folders and an older API", async t => {
  const calls = transport(t, [
    Response.json({ ...ticket, url: null, expires_in: 0 }), video(),
    Response.json({ detail: "Not Found" }, { status: 404 }), video(),
  ]);
  for (let i = 0; i < 2; i++) {
    assert.equal(await (await fetchAssetVideo(api, version, token)).text(), bytes);
    const [, content] = calls.splice(0, 2);
    assert.equal(content.url, base + "/content");
    assert.equal(content.headers.Authorization, "Bearer " + token);
  }
});

test("access errors and invalid tickets cannot redirect, expose credentials or trigger a fallback", async t => {
  const denials = [401, 403, 404, 500].map(status => Response.json({ detail: "素材不可访问。" }, { status }));
  const invalid = [
    null, {}, { ...ticket, expires_in: 0 }, { ...ticket, expires_in: 301 }, { ...ticket, url: null },
    { ...ticket, url: null, expires_in: 0, sha256: null }, { ...ticket, size_bytes: Number.MAX_SAFE_INTEGER + 1 },
    { ...ticket, size_bytes: 0 }, { ...ticket, sha256: "not-a-digest" },
    { ...ticket, url: ticket.url + "&sig=duplicate" }, { ...ticket, url: ticket.url.replace("uid=", "key=") },
    ...["https://other.example.org" + ticket.url, "//other.example.org/", ticket.url.replace(version, "other"),
      ticket.url.replace("/media?", "/content?"), ticket.url + "#fragment"].map(url => ({ ...ticket, url })),
  ].map(access => Response.json(access));
  const cases = [...denials, ...invalid, new Response("", { status: 404 }), new Error(token)];
  const calls = transport(t, [...cases]);
  for (const [index] of cases.entries()) {
    await assert.rejects(fetchAssetVideo(api, version, token), err => {
      assert.match(err.message, /素材/);
      assert(!err.message.includes(token));
      assert(!err.message.includes(query));
      return true;
    });
    assert.equal(calls.length, index + 1);
    assert.equal(calls[index].url, base + "/access");
  }
  await assert.rejects(fetchAssetVideo(api, "../unexpected", token), /素材/);
  assert.equal(calls.length, cases.length);
});

test("signed downloads fail closed on expiry, connection errors and same-size tampering", async t => {
  const replies = [new Response(ticket.url, { status: 403 }), new Error(ticket.url),
    Response.redirect(api + ticket.url), new Response("short"),
    new Response("X" + bytes.slice(1))];
  const calls = transport(t, replies.flatMap(r => [Response.json(ticket), r]));
  for (const [index] of replies.entries()) {
    await assert.rejects(fetchAssetVideo(api, version, token), err => {
      assert.match(err.message, index < 3 ? /读取失败/ : /不一致/);
      assert(!err.message.includes(query));
      return true;
    });
    assert.equal(calls.length, 2 * (index + 1));
    assert.equal(calls.at(-1).url, api + ticket.url);
  }
});

test("unsigned folders still require exact size and SHA-256 when access provides a digest", async t => {
  const unsigned = { ...ticket, url: null, expires_in: 0 };
  const replies = [new Response("short"), new Response("X" + bytes.slice(1))];
  const calls = transport(t, replies.flatMap(reply => [Response.json(unsigned), reply]));
  for (const [index] of replies.entries()) {
    await assert.rejects(fetchAssetVideo(api, version, token), /不一致/);
    assert.equal(calls.length, 2 * (index + 1));
    assert.equal(calls.at(-1).url, base + "/content");
  }
});

test("large blob digest never requests an array buffer for the whole file", async () => {
  const data = Buffer.alloc(2 * 1024 * 1024 + 5, 27);
  const blob = new Blob([data]);
  blob.arrayBuffer = () => { throw new Error("unbounded read"); };
  assert.equal(await blobSHA256(blob), createHash("sha256").update(data).digest("hex"));
});

test("an unsigned proxy is fetched only as a preview", async t => {
  const calls = transport(t, [
    Response.json({ ...ticket, proxy: true, url: null, expires_in: 0 }), video(),
  ]);
  assert.equal(await (await fetchAssetVideo(api, version, token)).text(), bytes);
  assert.equal(calls.at(-1).url, base + "/content?preview=true");
});

test("stream ZIP to disk and abort incomplete writes", async t => {
  const events = [];
  const handle = { createWritable: async () => new WritableStream({
    write(chunk) { events.push(chunk.length); },
    close() { events.push("close"); },
    abort() { events.push("abort"); },
  }) };
  globalThis.window = { showSaveFilePicker: async () => handle };
  Object.defineProperty(navigator, "userActivation", { value: { isActive: true }, configurable: true });
  t.after(() => {
    delete globalThis.window;
    delete navigator.userActivation;
  });
  const zip = length => async () => {
    const response = new Response(new Uint8Array(12), { headers: { "Content-Length": String(length) } });
    response.blob = () => { throw new Error("unexpected blob"); };
    return response;
  };
  await saveZip("demo.zip", zip(12));
  await assert.rejects(saveZip("demo.zip", zip(14)), /不完整/);
  assert.deepEqual(events, [12, "close", 12, "abort"]);
});
