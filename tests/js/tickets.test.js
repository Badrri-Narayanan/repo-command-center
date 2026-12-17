import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  DEFAULT_TICKET_PATTERN, filterTickets, groupTickets, isCheckedOut, pickBranch, switchPlan, ticketKey, ticketRegex, ticketUrl,
} from "../../rcc/ui/static/js/tickets.js";
import { branchBadges, repoLineHTML, ticketBoardHTML, ticketRowHTML } from "../../rcc/ui/static/js/tickets-view.js";
import { NOW_MS, NOW_S, repo } from "./fakes.js";

const local = (name, ts, extra = {}) => ({ name, local: true, ts, sha: "abc1234", upstream: `origin/${name}`, ahead: 0, behind: 0, gone: false, ...extra });
const remote = (name, ts) => ({ name, local: false, ts, sha: "def5678" });
const regex = ticketRegex(null);

function sample() {
  return groupTickets([
    { name: "web", status: repo("web", { branch: "feat/OFF-12-login" }), branches: [local("feat/OFF-12-login", NOW_S - 60), local("main", NOW_S)] },
    { name: "api", status: repo("api"), branches: [remote("feat/OFF-12-login", NOW_S - 600), local("fix/OFF-7", NOW_S - 86400), local("main", NOW_S)] },
    { name: "docs", status: repo("docs"), branches: [local("off-12-notes", NOW_S - 30)] },
  ], regex);
}

describe("ticket keys", () => {
  it("finds the first key in a branch name with the default pattern", () => {
    assert.equal(ticketKey("feat/OFF-1234-add-login", regex), "OFF-1234");
    assert.equal(ticketKey("PAY2-9", regex), "PAY2-9");
    assert.equal(ticketKey("main", regex), null);
    assert.equal(ticketKey("feat/off-12", regex), null);
  });

  it("uses a custom pattern and upper-cases what it finds", () => {
    const custom = ticketRegex("[a-zA-Z]+-\\d+");
    assert.equal(ticketKey("feat/off-12", custom), "OFF-12");
    assert.equal(ticketRegex("#\\d+").source, "#\\d+");
  });

  it("falls back to the default for a pattern the browser can't use or that matches nothing", () => {
    for (const pattern of [null, "", "(", "x*"]) assert.equal(ticketRegex(pattern).source, DEFAULT_TICKET_PATTERN);
  });

  it("builds the ticket link from the template", () => {
    assert.equal(ticketUrl("https://jira.example.com/browse/{key}", "OFF-1"), "https://jira.example.com/browse/OFF-1");
    assert.equal(ticketUrl("https://x/{key}?q={key}", "A&B-1"), "https://x/A%26B-1?q=A%26B-1");
    assert.equal(ticketUrl(null, "OFF-1"), null);
  });
});

describe("groupTickets", () => {
  it("groups branches by key across repos, newest activity first", () => {
    const tickets = sample();
    assert.deepEqual(tickets.map(t => [t.key, t.repos.map(r => r.name)]), [["OFF-12", ["api", "web"]], ["OFF-7", ["api"]]]);
    assert.equal(tickets[0].ts, NOW_S - 60);
  });

  it("keeps every matching branch of a repo and picks one to switch to", () => {
    const tickets = groupTickets([{ name: "web", status: repo("web"), branches: [
      local("fix/OFF-1-b", 30), remote("feat/OFF-1-c", 40), local("feat/OFF-1-a", 20)] }], regex);
    const [web] = tickets[0].repos;
    assert.deepEqual(web.branches.map(b => b.name), ["fix/OFF-1-b", "feat/OFF-1-c", "feat/OFF-1-a"]);
    assert.equal(web.branch.name, "fix/OFF-1-b");
  });

  it("handles repos without branches or timestamps", () => {
    assert.deepEqual(groupTickets([{ name: "x", status: repo("x") }], regex), []);
    const [ticket] = groupTickets([{ name: "x", status: repo("x"), branches: [{ name: "AB-1", local: true }] }], regex);
    assert.equal(ticket.ts, 0);
  });

  it("orders tickets with the same time by key", () => {
    const tickets = groupTickets([{ name: "x", status: repo("x"), branches: [local("BC-1", 5), local("AB-1", 5)] }], regex);
    assert.deepEqual(tickets.map(t => t.key), ["AB-1", "BC-1"]);
  });
});

describe("pickBranch and switchPlan", () => {
  it("prefers the checked-out branch, then the newest local, then remote", () => {
    const branches = [remote("r/A-1", 9), local("old/A-1", 1), local("cur/A-1", 0)];
    assert.equal(pickBranch({ status: repo("x", { branch: "cur/A-1" }), branches }).name, "cur/A-1");
    assert.equal(pickBranch({ status: repo("x"), branches }).name, "old/A-1");
    assert.equal(pickBranch({ status: undefined, branches: [remote("r/A-1", 9)] }).name, "r/A-1");
  });

  it("switches only the repos not already on their branch", () => {
    const [ticket] = sample();
    assert.equal(isCheckedOut(ticket.repos[1]), true);
    assert.equal(isCheckedOut({ status: repo("x", { branch: "a", detached: true }), branch: { name: "a" } }), false);
    assert.deepEqual(switchPlan(ticket), { names: ["api"], branchFor: { api: "feat/OFF-12-login" } });
  });
});

describe("filterTickets", () => {
  it("matches key, repo or branch, ignoring case", () => {
    const tickets = sample();
    assert.equal(filterTickets(tickets, "  "), tickets);
    assert.deepEqual(filterTickets(tickets, "off-7").map(t => t.key), ["OFF-7"]);
    assert.deepEqual(filterTickets(tickets, "WEB").map(t => t.key), ["OFF-12"]);
    assert.deepEqual(filterTickets(tickets, "login").map(t => t.key), ["OFF-12"]);
    assert.deepEqual(filterTickets(tickets, "nothing"), []);
  });
});

describe("ticket view HTML", () => {
  const board = (overrides = {}) => ({ tickets: sample(), loading: 0, failed: [], query: "", pattern: DEFAULT_TICKET_PATTERN,
    url: null, editors: [{ id: "vscode", label: "VS Code", short: "VS" }], nowMs: NOW_MS, ...overrides });

  it("shows loading, failures and the empty states", () => {
    assert.match(ticketBoardHTML(board({ loading: 3 })), /Reading the branches of 3 repo\(s\)/);
    const empty = ticketBoardHTML(board({ tickets: [], failed: ["a", "b"] }));
    assert.match(empty, /Couldn't read the branches of 2 repo\(s\)/);
    assert.match(empty, /pattern <code>\[A-Z\]\[A-Z0-9\]\+-\\d\+<\/code>/);
    assert.match(ticketBoardHTML(board({ tickets: [], query: "<x>" })), /No tickets match “&lt;x&gt;”/);
  });

  it("renders one row per ticket with repos, age and actions", () => {
    const html = ticketBoardHTML(board());
    assert.equal(html.match(/<tr data-ticket=/g).length, 2);
    assert.match(html, /OFF-12<small>2 repo\(s\)/);
    assert.match(html, /1m ago/);
    assert.match(html, /data-tswitch="OFF-12"\s+title="Switch 1 repo\(s\) to their OFF-12 branch">Switch 1</);
    assert.match(html, /data-topen="vscode" data-ticket="OFF-12"/);
    assert.doesNotMatch(html, /tnote/);
  });

  it("links the key when a ticket URL is set and disables Switch when every repo is on it", () => {
    const [, single] = sample();
    const onIt = { ...single, repos: single.repos.map(r => ({ ...r, status: { ...r.status, branch: r.branch.name } })) };
    const html = ticketRowHTML(onIt, board({ url: "https://jira.example.com/browse/{key}" }));
    assert.match(html, /<a href="https:\/\/jira.example.com\/browse\/OFF-7" target="_blank" rel="noopener">OFF-7 ↗<\/a>/);
    assert.match(html, /disabled[\s\S]*All on it/);
  });

  it("describes each repo's branch", () => {
    const [ticket] = sample();
    const [api, web] = ticket.repos;
    assert.match(repoLineHTML(web), /class="branch default" title="Checked out">● ⎇ feat\/OFF-12-login/);
    assert.match(repoLineHTML(web), /href="https:\/\/github.com\/acme\/web\/compare\/feat\/OFF-12-login\?expand=1"/);
    assert.match(repoLineHTML(api), /class="branch other"[^>]*>⎇ feat\/OFF-12-login<\/span>/);
    assert.match(repoLineHTML(api), /remote only/);
    const two = { ...web, branches: [web.branch, local("fix/OFF-12-b", 1)] };
    assert.match(repoLineHTML(two), /\+1 more/);
    assert.doesNotMatch(repoLineHTML({ ...web, status: repo("web", { web: null, branch: "feat/OFF-12-login" }) }), /PR ↗/);
    assert.match(repoLineHTML({ ...web, branch: { ...web.branch, name: "<b>" } }), /⎇ &lt;b&gt;/);
  });

  it("badges ahead, behind, gone, unpushed and uncommitted work", () => {
    const text = badges => badges.map(b => b.replace(/<[^>]+>/g, "")).join(" | ");
    assert.equal(text(branchBadges(local("a", 1, { ahead: 2, behind: 1 }), true)), "↓ 1 | ↑ 2 | ± uncommitted");
    assert.equal(text(branchBadges(local("a", 1, { gone: true }), false)), "remote deleted");
    assert.equal(text(branchBadges(local("a", 1, { upstream: null }), false)), "not pushed");
    assert.equal(text(branchBadges(local("a", 1), false)), "");
    assert.equal(text(branchBadges(remote("a", 1), true)), "remote only");
  });

  it("marks uncommitted work only on the checked-out branch", () => {
    const [ticket] = sample();
    const web = { ...ticket.repos[1], status: repo("web", { branch: "feat/OFF-12-login", unstaged: 2 }) };
    assert.match(repoLineHTML(web), /± uncommitted/);
    const api = { ...ticket.repos[0], status: repo("api", { unstaged: 2 }) };
    assert.doesNotMatch(repoLineHTML(api), /uncommitted/);
  });
});
