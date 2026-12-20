import assert from "node:assert/strict";
import { test } from "node:test";
import { readFileSync } from "node:fs";
import { routeGroups, navigation, projectUrl } from "../src/features/workbench/api.ts";
import { remember, readPreference,
  railKey, isCompact, canConfigure, waitingCount } from "../src/features/workbench/shell.ts";
import { palette, paletteStyles, designTokens } from "../src/features/workbench/palette.ts";

test("the server and Ant controls stay light even with the old dark preference", async () => {
  const source = path => readFileSync(new URL("../src/" + path, import.meta.url), "utf8");
  const layout = source("app/layout.tsx");
  const provider = source("features/video-tools/VideoToolsProvider.tsx");
  const shell = source("features/workbench/WorkspaceShell.tsx");
  assert.match(layout, /data-api-status=/);
  assert.match(layout, /data-theme="light"/);
  assert.match(source("app/styles.css"), /color-scheme: light;/);
  assert.match(provider, /algorithm: theme.defaultAlgorithm/);
  assert.doesNotMatch(layout + provider + shell + source("features/workbench/shell.ts"),
    /video-workbench\.theme|themeKey|nextTheme|dataset\.theme|darkAlgorithm|切换到(?:白色|暗黑)/);

  const reads = [];
  globalThis.window = {localStorage:{getItem(key) { reads.push(key); return "dark"; }}};
  try {
    const fresh = await import("../src/features/workbench/palette.ts?cached=dark");
    assert.deepEqual(reads, []);
    assert.deepEqual(fresh.designTokens, designTokens);
    assert.equal(designTokens.colorBgContainer, "#ffffff");
    assert.equal(designTokens.colorBgElevated, "#ffffff");
    assert.equal(designTokens.colorText, palette["text-primary"]);
    assert.ok(paletteStyles.includes("--vw-brand-primary:" + designTokens.colorPrimary));
    assert.doesNotMatch(paletteStyles, /dark/);
  } finally { delete globalThis.window; }
});

test("body text, muted labels, links, and the primary action meet 4.5:1 contrast", () => {
  function luminance(hex) {
    const rgb = hex.slice(1).match(/../g).map(part => Number.parseInt(part, 16) / 255);
    const [r, g, b] = rgb.map(v => v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4);
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  }
  function check(light, ink) {
    assert.ok((luminance(light) + 0.05) / (luminance(ink) + 0.05) >= 4.5, ink + " on " + light);
  }
  for (const bg of ["bg-canvas", "bg-surface", "bg-elevated", "bg-inset"]) {
    for (const text of ["text-primary", "text-secondary", "text-muted", "brand-highlight"]) {
      check(palette[bg], palette[text]);
    }
  }
  check(palette["brand-on"], designTokens.colorPrimary);
  check(palette["brand-primary-soft"], palette["brand-highlight"]);
});

test("preferences persist independently and blocked storage never breaks navigation", () => {
  const items = new Map();
  const home = railKey("/");
  const production = railKey("/tools/local-mix");
  assert.notEqual(home, production);
  assert.equal(production, railKey("/tools/viral-clone"));
  assert.equal(production, railKey("/studio"));
  assert.ok(isCompact("/studio", null));
  assert.equal(home, railKey("/tools/research"));
  assert.equal(isCompact("/", null), false);
  assert.equal(isCompact("/tools/local-mix", "garbage"), true);
  try {
    globalThis.window = { localStorage: {getItem: key => items.get(key) ?? null, setItem: (key,v) => items.set(key,v)} };
    remember(home, "compact");
    remember(production, "expanded");
    assert.equal(isCompact("/orchestrator", readPreference(home)), true);
    assert.equal(isCompact("/tools/viral-clone", readPreference(production)), false);
    globalThis.window = { get localStorage() {throw Error("disabled");} };
    assert.doesNotThrow(() => remember(home, "compact"));
    assert.equal(readPreference(home), null);
  } finally { delete globalThis.window; }
});

test("sidebar has six active destinations, plus settings outside the main group", () => {
  assert.deepEqual(navigation.map(i=>i[1]), ["总控数据","热点采集","视频制作","资产库","发布","AI 对话"]);
  const shell = readFileSync(new URL("../src/features/workbench/WorkspaceShell.tsx",import.meta.url),"utf8");
  assert.match(shell,/ws-foot[\s\S]+projectUrl\("\/settings", project.id\)[\s\S]+项目与费用/);
  assert.doesNotMatch(JSON.stringify(routeGroups)+shell,/element-swap|规划中|后端就绪/);
  for (const [route] of navigation) assert.equal(projectUrl(route, "p"), route + "?projectId=p");
  assert.equal(projectUrl("/studio?tab=clone","p"),"/studio?tab=clone&projectId=p");
  assert.equal(canConfigure("member"), false);
  assert.equal(canConfigure(undefined), false);
  for (const role of ["editor","admin"]) assert.ok(canConfigure(role));
});

test("waiting gate count includes older pages, ignores repeated ids and supports cancellation", async () => {
  const controller = new AbortController();
  const offsets = [];
  const api = { list: async offset => {
    offsets.push(offset);
    if (!offset) return Array.from({ length:50 }, (_,i) => ({id:i,status:i ? "completed" : "waiting_gate"}));
    return [{id:0,status:"waiting_gate"},{id:50,status:"waiting_gate"},{id:51,status:"running"}];
  }};
  assert.equal(await waitingCount(api, controller.signal), 2);
  assert.deepEqual(offsets, [0,50]);
  controller.abort();
  await assert.rejects(waitingCount(api, controller.signal), {name:"AbortError"});
});
