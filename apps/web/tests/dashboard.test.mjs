import assert from "node:assert/strict";
import { test } from "node:test";
import { analyticsApi } from "../src/features/workbench/analytics.ts";
import {
  breakdown, efficiency, leaders, loadWindow, mergeVideos, snapshotWindow,
} from "../src/features/workbench/metrics.ts";

const current = {
  id: "current", date_start: "2026-01-08", date_end: "2026-01-15", created_at: "2026-01-16",
  market: "A", currency: "AAA", timezone: "UTC", shop_label: "test",
};
const previous = { ...current, id: "previous", date_start: "2026-01-01", date_end: "2026-01-08" };
const a = {
  video_id: "1", category: "A", author_id: "100", author_name: "same", gmv: "10.10",
  sku_orders: 1, views: 200, product_clicks: 10, ctor: "0.20", attributed_gmv: "2",
  video_finish_rate: "0.60", engagement_rate: "0.05",
};
const b = {
  ...a, video_id: "2", author_id: "101", gmv: "20.20", sku_orders: 2, views: 800,
  product_clicks: 30, ctor: "0.40", video_finish_rate: "0.30", engagement_rate: "0.1",
};

test("ranges use the anchor's exclusive end and never mix periods, stores, markets, currencies or timezones", () => {
  const month = { ...current, id: "month", date_start: "2025-12-16" };
  const overlap = { ...current, id: "overlap", date_start: "2026-01-07", date_end: "2026-01-10" };
  const older = { ...current, id: "older", date_start: "2025-12-17", date_end: "2026-01-01" };
  const later = { ...current, id: "later", date_start: "2026-01-15", date_end: "2026-01-16" };
  const foreign = ["market","shop_label","currency","timezone"].map((k, i) =>
    ({ ...previous, id: String(i), [k]: "other", created_at: "2026-01-17" }));
  const list = [month, overlap, older, ...foreign, current, previous, later];
  assert.deepEqual(snapshotWindow(list,current,"7"), [current]);
  assert.deepEqual(snapshotWindow(list,current,"14"), [current, previous]);
  assert.deepEqual(snapshotWindow(list,current,"30"), [current, previous, older]);
  assert.deepEqual(snapshotWindow(list,current,"all"), [current, later, previous, older]);
  assert.deepEqual(snapshotWindow([month], month, "7"), []);
  assert.deepEqual(snapshotWindow(list, month, "30"), [month]);
});

test("snapshot pagination includes every imported row, rejects partial receipts and honours cancellation", async () => {
  const calls = [];
  const videos = Array.from({length: 201}, (_, i) => ({ video_id: String(i) }));
  const api = analyticsApi("p", async url => {
    calls.push(url);
    return url.endsWith("offset=0") ? videos.slice(0, 200) : videos.slice(200);
  });
  const snapshot = {...current, loaded_count: 201};
  const ctrl = new AbortController();
  assert.deepEqual(await api.videos(snapshot, ctrl.signal), videos);
  assert.deepEqual(calls, [0, 200].map(offset =>
    "/projects/p/analytics/tts/snapshots/current/videos?limit=200&offset=" + offset));
  ctrl.abort();
  await assert.rejects(api.videos(snapshot,ctrl.signal), {name: "AbortError"});
  await assert.rejects(analyticsApi("p",async()=>[]).videos(snapshot), /完整/);
  await assert.rejects(analyticsApi("p",async()=>[a,a]).videos({...current,loaded_count:2}), /不一致/);
});

test("exact decimal inputs, clicks-weighted CTOR and view-weighted engagement and completion", () => {
  const rows = [a, b];
  assert.deepEqual(efficiency(rows), {
    gmv: 30.3, orders: 3, views: 1000, videos: 2, mean: 15.15, aov: 10.1,
    gpm: 30.3, ctor: 0.35, er: 0.09, finish: 0.36,
  });
  assert.equal(efficiency([{...a, gmv:"1E-1"}, {...b, gmv:"0.2"}]).gmv, 0.3);
  assert.equal(breakdown(rows, "category")[0].videos, 2);
  assert.deepEqual(breakdown(rows, "creator").map(r=>r.authorId), ["101", "100"]);
});

test("no fabrication for missing values, zero amounts or zero denominators", () => {
  const empty = efficiency([]);
  for (const k of ["gmv","mean","aov","gpm","ctor","finish","er","orders","views"]) assert.equal(empty[k],null);
  const zero = efficiency([{ ...a, gmv:"0", sku_orders:0, views:0, product_clicks:0 }]);
  assert.equal(zero.gmv, 0);
  assert.equal(zero.mean, 0);
  assert.equal(zero.orders, 0);
  for (const k of ["aov","gpm","ctor","finish","er"]) assert.equal(zero[k],null);
  const partial = efficiency([a, {...b, gmv:null, ctor:null, engagement_rate:null, video_finish_rate:null}]);
  assert.equal(partial.gmv, 10.1);
  assert.equal(partial.mean, null);
  assert.equal(partial.gpm, null);
  assert.equal(partial.aov, null);
  assert.equal(partial.ctor, 0.2);
  assert.equal(partial.finish, 0.6);
  assert.equal(partial.er, 0.05);
});

test("a video present across independent periods counts once without leaking weights from missing periods", async () => {
  const oldA = {...a, category:"B", gmv:"1.31", views:8000, ctor:null, video_finish_rate:null, engagement_rate:null};
  const api = {videos: async snapshot=>snapshot===current ? [a,b] : [oldA]};
  const merged = await loadWindow(api,[current,previous],new AbortController().signal);
  assert.equal(merged.length,2);
  assert.equal(merged[0].category,"A");
  assert.equal(merged[0].gmv,"11.41");
  assert.equal(merged[0].views,8200);
  const totals = efficiency(merged);
  assert.equal(totals.gmv,31.61);
  assert.equal(totals.ctor,0.35);
  assert.equal(totals.finish,0.36);
  assert.equal(totals.er,0.09);
  assert.equal(totals.mean,15.805);
  assert.equal(breakdown(merged,"category")[0].videos,2);
});

test("four boards rank by their own observed metric and apply positive view/click requirements", () => {
  const rows = mergeVideos([a, b, {...a, video_id:"3", views:0, attributed_gmv:"100"},
    {...a, video_id:"4", product_clicks:0, ctor:"1", attributed_gmv:null}]);
  const ids = key=>leaders(rows,key).map(v=>v.video_id);
  assert.deepEqual(ids("attributed_gmv"),["2","1"]);
  assert.deepEqual(ids("ctor"),["2","1"]);
  assert.deepEqual(ids("video_finish_rate"),["1","4","2"]);
  assert.deepEqual(ids("engagement_rate"),["2","1","4"]);
});

test("creator IDs disambiguate repeated display names; missing IDs use normalized handles", () => {
  const author = breakdown([a,b],"creator");
  assert.equal(author.length, 2);
  assert.equal(author[0].name, "@same");
  assert.equal(author[0].handle,"same");
  assert.equal(breakdown([{...b,author_name:null}],"creator")[0].handle,"101");
  assert.equal(breakdown([{...a,author_id:null,author_name:" @Example "},
    {...b,author_id:null,author_name:"example"}],"creator").length, 1);
  assert.equal(breakdown([{...a,author_id:null,author_name:null}],"creator")[0].name,"未知达人");
  assert.equal(breakdown([{...a,category:"  A "}, {...b,category:"a"}],"category").length, 1);
});
