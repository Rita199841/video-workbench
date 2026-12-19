import assert from "node:assert/strict";
import { test } from "node:test";
import { demoRole, localEntryEnabled, switchDemoRole } from "../src/features/video-tools/local-demo.ts";

test("local sign-in is opt-in and scoped to the demo API", () => {
  const api = "http://127.0.0.1:8010";
  assert.ok(localEntryEnabled("1", api));
  for (const flag of [undefined, "0", "true", ""]) assert.equal(localEntryEnabled(flag, api), false);
  for (const host of [undefined, "http://127.0.0.1:8000", api + ".invalid"]) {
    assert.equal(localEntryEnabled("1", host), false);
  }
});

test("only the chosen view persists across tab reloads; denied storage is tolerated", () => {
  const original = Object.getOwnPropertyDescriptor(globalThis, "sessionStorage");
  const values = new Map();
  try {
    Object.defineProperty(globalThis, "sessionStorage", { configurable: true, value: {
      setItem: (name, value) => values.set(name, value),
      getItem: name => values.get(name),
    }});
    assert.equal(demoRole(), "admin");
    assert.equal(switchDemoRole("demo_admin"), "viewer");
    assert.equal(demoRole(), "viewer");
    assert.deepEqual([...values.values()], ["viewer"]);
    assert.equal(switchDemoRole("demo_viewer"), "admin");
    assert.equal(demoRole(), "admin");
    Object.defineProperty(globalThis, "sessionStorage", { get() { throw Error("denied"); } });
    assert.equal(switchDemoRole("demo_admin"), "viewer");
    assert.equal(demoRole(), "admin");
  } finally {
    if (original) Object.defineProperty(globalThis, "sessionStorage", original);
    else delete globalThis.sessionStorage;
  }
});
