import assert from "node:assert/strict";
import { beforeEach, describe, it } from "node:test";

import { diffFingerprints, LiveTiles, POLL_MS } from "../../rcc/ui/static/js/live.js";
import { makeStore, repo } from "./fakes.js";

describe("diffFingerprints", () => {
  it("splits repos into added, removed and changed", () => {
    const known = { same: "1", edited: "2", gone: "3", unloaded: undefined };
    const latest = { same: "1", edited: "9", fresh: "4", unloaded: "5" };
    assert.deepEqual(diffFingerprints(known, latest),
      { added: ["fresh"], removed: ["gone"], changed: ["edited", "unloaded"] });
  });

  it("finds nothing when they match", () => {
    assert.deepEqual(diffFingerprints({ a: "1" }, { a: "1" }), { added: [], removed: [], changed: [] });
  });
});

class FakeTimers {
  constructor() { this.pending = new Map(); this.seq = 0; this.delays = []; }
  setTimeout(fn, ms) { this.delays.push(ms); this.pending.set(++this.seq, fn); return this.seq; }
  clearTimeout(id) { this.pending.delete(id); }
}

describe("LiveTiles", () => {
  let store, api, runner, reloads, timers, live, visible;

  beforeEach(() => {
    store = makeStore([repo("a", { fingerprint: "1" }), repo("b", { fingerprint: "2" })]);
    api = { latest: { a: "1", b: "2" }, calls: 0, async fingerprints() { this.calls += 1; return { repos: this.latest }; } };
    runner = { loading: false, refreshed: [], async refresh(name) { this.refreshed.push(name); } };
    reloads = 0;
    visible = true;
    timers = new FakeTimers();
    live = new LiveTiles(api, store, runner, { reload: async () => { reloads += 1; }, visible: () => visible, timers });
  });

  it("refreshes only the repos whose fingerprint changed", async () => {
    api.latest = { a: "1", b: "7" };
    await live.check();
    assert.deepEqual(runner.refreshed, ["b"]);
    assert.equal(reloads, 0);
  });

  it("leaves busy repos to the runner", async () => {
    api.latest = { a: "8", b: "7" };
    store.busy.add("a");
    await live.check();
    assert.deepEqual(runner.refreshed, ["b"]);
  });

  it("reloads everything when a repo appears or disappears", async () => {
    for (const latest of [{ a: "1", b: "2", c: "3" }, { a: "1" }]) {
      api.latest = latest;
      await live.check();
    }
    assert.equal(reloads, 2);
    assert.deepEqual(runner.refreshed, []);
  });

  it("waits while a full load runs or another check is in flight", async () => {
    runner.loading = true;
    await live.check();
    runner.loading = false;
    live.checking = true;
    await live.check();
    assert.equal(api.calls, 0);
  });

  it("ignores a failed poll and can check again", async () => {
    api.fingerprints = async () => { throw new Error("server stopped"); };
    await live.check();
    assert.equal(live.checking, false);
  });

  it("polls on an interval, skipping while the page is hidden", async () => {
    live.start();
    assert.deepEqual([timers.delays, timers.pending.size], [[POLL_MS], 1]);
    visible = false;
    await [...timers.pending.values()][0]();
    assert.equal(api.calls, 0);
    visible = true;
    await live.tick();
    assert.equal(api.calls, 1);
    assert.equal(timers.pending.size, 1);
  });

  it("uses the global timers and a visible page by default", () => {
    const plain = new LiveTiles(api, store, runner);
    assert.equal(plain.visible(), true);
    plain.start();
    clearTimeout(plain.timer);
  });
});
