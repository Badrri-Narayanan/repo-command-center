import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { combineLanded, dayLabel, digestHTML, digestText, lastWorkday } from "../../rcc/ui/static/js/digest.js";
import { NOW_MS, NOW_S } from "./fakes.js";

const commit = (subject, overrides = {}) => ({ short: "abc1234", subject, branch: "main", author: "Ada", ts: NOW_S - 3600, ...overrides });
const mine = [
  { name: "api", digest: { me: "me@x", commits: [commit("Add login", { branch: "feat/OFF-12" }), commit("Fix <typo>")], more: false } },
  { name: "docs", digest: { me: "me@x", commits: [] } },
  { name: "old", digest: { me: null, commits: [], note: "no git user.email set for this repo" } },
  { name: "bad", error: "boom" },
];
const landed = [{ name: "web", branch: "main", between: "a1..b2", commits: [commit("Upstream fix", { author: "Bo" })] }];

describe("dates", () => {
  it("looks back to the last workday", () => {
    const cases = [[[2026, 11, 14], "2026-12-11"], [[2026, 11, 15], "2026-12-14"], [[2026, 11, 19], "2026-12-18"], [[2026, 11, 20], "2026-12-18"],
      [[2027, 0, 1], "2026-12-31"]];
    for (const [ymd, expected] of cases) assert.equal(lastWorkday(new Date(...ymd, 9)), expected);
  });

  it("labels a date with its weekday", () => {
    assert.equal(dayLabel("2026-12-16"), "Wed 2026-12-16");
  });
});

describe("combineLanded", () => {
  it("joins pulls of the same branch and replaces on another branch", () => {
    assert.deepEqual(combineLanded(undefined, { branch: "main", between: "a..b" }), { branch: "main", between: "a..b" });
    assert.deepEqual(combineLanded({ branch: "main", between: "a..b" }, { branch: "main", between: "b..c" }), { branch: "main", between: "a..c" });
    assert.deepEqual(combineLanded({ branch: "main", between: "a..b" }, { branch: "dev", between: "x..y" }), { branch: "dev", between: "x..y" });
  });
});

describe("digestText", () => {
  it("lists your commits by repo, then what was pulled", () => {
    assert.equal(digestText("2026-12-16", mine, landed), [
      "Since Wed 2026-12-16:", "api", "- Add login (feat/OFF-12)", "- Fix <typo> (main)", "",
      "Pulled in:", "web (main): 1 commit(s)", "- Upstream fix (Bo)"].join("\n"));
  });

  it("says when there's nothing and skips repos still loading", () => {
    assert.equal(digestText("2026-12-16", [{ name: "x", loading: true }], [{ name: "y", loading: true }]), "Since Wed 2026-12-16:\n- no commits");
  });
});

describe("digestHTML", () => {
  it("groups your commits and lists quiet, unset and failed repos", () => {
    const html = digestHTML("2026-12-16", mine, landed, NOW_MS);
    assert.match(html, /Your commits since Wed 2026-12-16 <small>2 in 1 repo\(s\) · as me@x<\/small>/);
    assert.match(html, /<h4>api<\/h4>/);
    assert.match(html, /Fix &lt;typo&gt;/);
    assert.match(html, /⎇ feat\/OFF-12/);
    assert.match(html, /Nothing in: docs/);
    assert.match(html, /No git user.email set in: old/);
    assert.match(html, /class="pnote error">Could not read: bad \(boom\)/);
    assert.match(html, /<h4>web <small>⎇ main · 1 commit\(s\)<\/small><\/h4>/);
    assert.match(html, /<span class="dauthor">Bo<\/span><span class="dage">1h ago/);
    assert.doesNotMatch(html, /No commits of yours/);
  });

  it("shows progress, an empty result, capped lists and pull states", () => {
    const loading = digestHTML("2026-12-16", [{ name: "a", loading: true }], [], NOW_MS);
    assert.match(loading, /reading 1 repo\(s\)…/);
    assert.doesNotMatch(loading, /No commits of yours/);
    assert.match(loading, /Nothing pulled yet/);
    assert.match(digestHTML("2026-12-16", [mine[1]], [], NOW_MS), /No commits of yours since then/);
    const capped = [{ name: "big", digest: { me: "me@x", commits: [commit("x")], more: true } }];
    assert.match(digestHTML("2026-12-16", capped, [], NOW_MS), /big <small>\(first 200\)<\/small>/);
    const pulls = digestHTML("2026-12-16", [], [{ name: "w", branch: "main", loading: true }, { name: "v", branch: "dev", error: "gone" }], NOW_MS);
    assert.match(pulls, /<h4>w <small>⎇ main<\/small><\/h4><div class="spinner">/);
    assert.match(pulls, /<p class="pnote error">gone<\/p>/);
  });
});
