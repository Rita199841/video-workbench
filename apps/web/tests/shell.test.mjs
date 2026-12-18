import assert from "node:assert/strict";
import { test } from "node:test";
import { readFileSync } from "node:fs";
import { routeGroups, navigation, projectUrl } from "../src/features/workbench/api.ts";
import { themeKey, themeValue, nextTheme, remember, readPreference,
  railKey, isCompact, resources, canConfigure, waitingCount } from "../src/features/workbench/shell.ts";
import { palette, paletteStyles, designTokens } from "../src/features/workbench/palette.ts";

test("theme defaults safely and matches root variables and Ant controls", () => {
  for (const invalid of [undefined, null, "auto", "Light", " ", true]) assert.equal(themeValue(invalid), "dark");
  assert.equal(nextTheme("dark"), "light");
  assert.equal(nextTheme("light"), "dark");
  for (const mode of ["light", "dark"]) {
    const tokens = designTokens(mode);
    assert.equal(tokens.colorPrimary, palette[mode]["brand-primary"]);
    assert.equal(tokens.colorBgElevated, palette[mode]["bg-elevated"]);
    assert.equal(tokens.colorText, palette[mode]["text-primary"]);
    assert.ok(paletteStyles.includes("html[data-theme=" + mode + "]"));
    assert.ok(paletteStyles.includes("--vw-brand-primary:" + tokens.colorPrimary));
  }
  const html = readFileSync(new URL("../src/app/layout.tsx", import.meta.url), "utf8");
  assert.match(html, /data-api-status=/);
  assert.match(html, /data-theme="dark"/);
});

test("preferences persist independently and blocked storage never breaks navigation", () => {
  const items = new Map();
  const home = railKey("/");
  const production = railKey("/tools/local-mix");
  assert.notEqual(home, production);
  assert.equal(production, railKey("/tools/viral-clone"));
  assert.equal(home, railKey("/tools/research"));
  assert.equal(isCompact("/", null), false);
  assert.equal(isCompact("/tools/local-mix", "garbage"), true);
  try {
    globalThis.window = { localStorage: {getItem: key => items.get(key) ?? null, setItem: (key,v) => items.set(key,v)} };
    remember(themeKey, nextTheme(themeValue(readPreference(themeKey))));
    remember(home, "compact");
    remember(production, "expanded");
    assert.equal(themeValue(readPreference(themeKey)), "light");
    assert.equal(isCompact("/orchestrator", readPreference(home)), true);
    assert.equal(isCompact("/tools/viral-clone", readPreference(production)), false);
    globalThis.window = { get localStorage() {throw Error("disabled");} };
    assert.doesNotThrow(() => remember(themeKey, "light"));
    assert.equal(themeValue(readPreference(themeKey)), "dark");
  } finally { delete globalThis.window; }
});

test("sidebar separates working routes, project panels and non-link roadmap labels", () => {
  assert.deepEqual([...routeGroups, ...resources].map(g => g.name), ["总控","内容生产","公共资源库","发布与度量"]);
  assert.equal(navigation.length, 5);
  assert.ok(!JSON.stringify([routeGroups, resources]).includes("element-swap"));
  for (const [route] of navigation) assert.equal(projectUrl(route, "p"), route + "?projectId=p");
  const items = resources.flatMap(group => group.items);
  const future = items.filter(i => i.status);
  assert.deepEqual(future.map(i => [i.label, i.status]), [
    ["脚本库","规划中"],["音频库","后端就绪"],["数据复盘","后端就绪"],
  ]);
  assert.ok(future.every(i => !i.href && !i.path));
  assert.deepEqual(items.filter(i=>!i.status).map(i=>i.id), ["assets","titles","publish","ledger"]);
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
