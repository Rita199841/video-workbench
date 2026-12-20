import assert from "node:assert/strict";
import test from "node:test";
import { assetApi, categories, products, studioUrl } from "../src/features/assets/api.ts";
import { assetLabel } from "../src/features/titles/api.ts";

const catalog = {
  product_catalog: { P: "产品一", Z: "空产品" },
  category_catalog: { X: { category_cn: "分类一", scope: "sku" } },
  category_fallback_map: { X: ["Y"] },
};

test("the asset picker keeps common, empty products, imported categories and unregistered stock", () => {
  const groups = [
    { product_code: "P", total: 3, categories: { X: 2, unclassified: 1 } },
    { product_code: "constructor", total: 1, categories: { OTHER: 1 } },
  ];
  assert.deepEqual(products(catalog, groups), [
    { value: "common", label: "通用", count: 0 }, { value: "P", label: "产品一", count: 3 },
    { value: "Z", label: "空产品", count: 0 }, { value: "constructor", label: "constructor", count: 1 },
  ]);
  assert.deepEqual(categories(catalog, groups), [
    { value: "X", label: "分类一" }, { value: "OTHER", label: "OTHER" }, { value: "Y", label: "Y" },
  ]);
});

test("product then category filters never send the synthetic unclassified bucket to /assets", async () => {
  const calls = [];
  const api = assetApi(async path => {
    calls.push(path);
    return [{ category_code: "X" }, { category_code: null }];
  });
  await api.catalog("p");
  await api.summary("p");
  await api.media("p", "P", "X");
  assert.deepEqual(await api.media("p", "P", "unclassified"), [{ category_code: null }]);
  assert.deepEqual(calls, [
    "/projects/p/asset-catalog", "/assets/summary?project_id=p",
    "/assets?project_id=p&product_code=P&category_code=X", "/assets?project_id=p&product_code=P",
  ]);
});

test("classification, partial pack update and CSV import use distinct endpoints and keep the raw CSV", async () => {
  const calls = [];
  const api = assetApi(async (path, init) => calls.push([init.method, path, JSON.parse(init.body)]));
  const assignment = { product_code: "P", category_code: null };
  const csv = "\ufeffcategory_cn,category_code,scope,notes\n分类一,X,sku,\"a,b\"\n";
  const patch = { category_fallback_map: { X: ["Y", "Z"] } };
  await api.classify("asset", assignment);
  await api.saveCatalog("p", patch);
  await api.importCsv("p", csv);
  assert.deepEqual(calls, [
    ["PATCH", "/assets/asset/classification", assignment],
    ["PATCH", "/projects/p", { pack_config: patch }],
    ["POST", "/projects/p/asset-catalog/import", { category_map_csv: csv }],
  ]);
});

test("upload attaches scope and product on ticket creation, preserves the MP4 and rejects unlinked references", async () => {
  const file = new File(["test"], "take.MP4", { type: "video/mp4" });
  const calls = [];
  const api = assetApi(async (path, init) => {
    calls.push([path, init.method, init.body]);
    return { id: "ticket" };
  });
  const assignment = { product_code: "P", category_code: "X" };
  await assert.rejects(api.upload("p", file, "reference_only", assignment), /来源链接/);
  assert.equal(calls.length, 0);
  await api.upload("p", file, "licensed_editable", assignment, "https://example.invalid/");
  assert.deepEqual(JSON.parse(calls[0][2]), {
    project_id: "p", name: "take.MP4", size_bytes: 4, scope: "licensed_editable", ...assignment,
  });
  assert.deepEqual(calls[1], ["/uploads/ticket/content", "PUT", file]);
  assert.deepEqual(calls[2].slice(0, 2), ["/uploads/ticket/complete", "POST"]);
  await api.upload("p", file, "reference_only", assignment, " https://example.invalid/ ");
  assert.equal(JSON.parse(calls[3][2]).reference_url, "https://example.invalid/");
});

test("script filtering encodes search terms and passes the exact matching identities into each studio mode", async () => {
  const api = assetApi(async path => new URL(path, "https://example.invalid"));
  const url = await api.scripts("p", "track_a", "  hook & 画面  ", 6, 6);
  assert.equal(url.pathname, "/assets/scripts");
  assert.deepEqual(Object.fromEntries(url.searchParams), {
    project_id: "p", source: "track_a", search: "hook & 画面", offset: "6", limit: "6",
  });
  const row = { run_id: "r", research_item_id: "i", asset_version_id: "v", script_version_id: "s" };
  for (const source of ["track_a", "analysis", "storyboard"]) {
    const link = new URL(studioUrl("p", { ...row, source }, "analysis"), "https://example.invalid");
    assert.equal(link.pathname, "/studio");
    assert.deepEqual(Object.fromEntries(link.searchParams), {
      tab: source === "track_a" ? "mix" : "clone", projectId: "p", source, runId: "r",
      refAssetId: "v", researchItemId: "i",
      ...(source === "analysis" ? { analysisId: "r" } :
        source === "storyboard" ? { scriptVersionId: "s", analysisId: "analysis" } : {}),
    });
  }
  assert.throws(() => studioUrl("p", { ...row, source: "storyboard" }), /版本已变化/);
});

test("title evidence removes only system lane prefixes, never words inside quotes", () => {
  assert.equal(assetLabel("历史交付 · A 线 · 预检 v2 · 混剪 v2"), "历史交付 · 预检 v2 · 混剪 v2");
  assert.equal(assetLabel("B 线 · 复刻 v1"), "复刻 v1");
  assert.equal(assetLabel("A 线第2段 · 用户提到 B 线"), "混剪第2段 · 用户提到 B 线");
});
