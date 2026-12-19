import assert from "node:assert/strict";
import { test } from "node:test";
import { createCoverSession } from "../src/app/cover-session.ts";

test("entry persists for the tab, never intercepts tools, and resets for a fresh tab", () => {
  const values = new Map();
  const storage = () => ({
    getItem: key => values.get(key) ?? null,
    setItem: (key,value) => values.set(key,value),
  });
  const cover = createCoverSession(storage);
  assert.equal(cover.shouldShow(false, false), false);
  assert.equal(cover.shouldShow(true, false), true);
  cover.enter();
  assert.equal(values.get("sunsort_cover_entered"), "1");
  assert.equal(createCoverSession(storage).shouldShow(true, false), false);
  values.clear();
  assert.equal(createCoverSession(storage).shouldShow(true, false), true);
});

test("cover=0 skips only on home and survives removal of query parameters", () => {
  const items = new Map();
  const storage = () => ({getItem: key=>items.get(key), setItem:(key,value)=>items.set(key,value)});
  const cover = createCoverSession(storage);
  assert.equal(cover.shouldShow(false, true), false);
  assert.equal(items.size,0);
  assert.equal(cover.shouldShow(true, true), false);
  assert.equal(createCoverSession(storage).shouldShow(true, false), false);
});

test("blocked session storage still permits entry and same-page navigation", () => {
  const cover = createCoverSession(()=>{throw Error("blocked");});
  assert.equal(cover.shouldShow(true, false), true);
  cover.enter();
  assert.equal(cover.shouldShow(true, false), false);
});
