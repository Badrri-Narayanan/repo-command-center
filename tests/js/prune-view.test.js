import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { choicesByRepo, deleteLabel, pruneGroupsHTML } from "../../rcc/ui/static/js/prune-view.js";
import { NOW_MS, NOW_S } from "./fakes.js";

const branch = (name, overrides = {}) => ({ name, sha: "a".repeat(40), reason: "merged", unmerged: 0, rel: "2 days ago", subject: "done", ...overrides });

describe("prune preview", () => {
  it("lists each repo's prunable branches, ticked, with the reason", () => {
    const html = pruneGroupsHTML([{ name: "svc", default: "main", fetchedAt: NOW_S - 3600, branches: [
      branch("old"), branch("feat/squashed", { reason: "gone", unmerged: 3 }),
    ] }], NOW_MS);
    assert.match(html, /<h3>svc <small>default main · fetched 1h ago<\/small><\/h3>/);
    assert.match(html, /data-repo="svc" data-branch="old" checked>/);
    assert.match(html, /<code>old<\/code><span class="badge clean"[^>]*>merged</);
    assert.match(html, /<code>feat\/squashed<\/code><span class="badge behind"[^>]*>remote deleted</);
    assert.match(html, /3 commit\(s\) not on main/);
    assert.equal(html.match(/pwarn/g).length, 1);
  });

  it("shows loading, errors and empty repos", () => {
    const html = pruneGroupsHTML([
      { name: "a", loading: true },
      { name: "b", error: "boom <x>" },
      { name: "c", default: "main", fetchedAt: null, branches: [] },
    ], NOW_MS);
    assert.match(html, /<h3>a<\/h3><div class="spinner">/);
    assert.match(html, /class="pnote error">boom &lt;x&gt;/);
    assert.match(html, /fetched never/);
    assert.match(html, /Nothing to prune\./);
  });

  it("escapes branch names and subjects", () => {
    const html = pruneGroupsHTML([{ name: "r", default: "main", fetchedAt: null,
      branches: [branch(`"><img src=x>`, { subject: "<script>", reason: "weird" })] }], NOW_MS);
    assert.doesNotMatch(html, /<img|<script/);
    assert.doesNotMatch(html, /badge/);
  });

  it("labels the button and groups picks by repo", () => {
    assert.equal(deleteLabel(1), "Delete 1 branch");
    assert.equal(deleteLabel(0), "Delete 0 branches");
    assert.deepEqual(choicesByRepo([{ repo: "a", branch: "x" }, { repo: "b", branch: "y" }, { repo: "a", branch: "z" }]),
      { a: ["x", "z"], b: ["y"] });
  });
});
