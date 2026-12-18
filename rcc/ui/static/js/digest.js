import { esc, timeAgo } from "./util.js";

const DAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];

const isoDate = date =>
  `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;

/** Friday on a Monday or weekend, otherwise yesterday, as YYYY-MM-DD in local time. Same rule as `rcc digest`. */
export function lastWorkday(today) {
  const back = { 1: 3, 0: 2, 6: 1 }[today.getDay()] ?? 1;
  return isoDate(new Date(today.getFullYear(), today.getMonth(), today.getDate() - back));
}

export function dayLabel(iso) {
  const [year, month, day] = iso.split("-").map(Number);
  return `${DAYS[new Date(year, month - 1, day).getDay()]} ${iso}`;
}

/** Two pulls of the same branch add up: from the first one's start to the last one's end. */
export function combineLanded(previous, next) {
  if (!previous || previous.branch !== next.branch) return next;
  return { branch: next.branch, between: `${previous.between.split("..")[0]}..${next.between.split("..")[1]}` };
}

/**
 * The digest as text for a chat or a standup note.
 * `mine` is [{ name, digest }] and `landed` is [{ name, branch, commits }]; repos with nothing are left out.
 */
export function digestText(since, mine, landed) {
  const lines = [`Since ${dayLabel(since)}:`];
  const active = mine.filter(repo => repo.digest?.commits?.length);
  for (const { name, digest } of active) {
    lines.push(name, ...digest.commits.map(c => `- ${c.subject} (${c.branch})`));
  }
  if (!active.length) lines.push("- no commits");
  const pulled = landed.filter(repo => repo.commits?.length);
  if (pulled.length) {
    lines.push("", "Pulled in:");
    for (const { name, branch, commits } of pulled) {
      lines.push(`${name} (${branch}): ${commits.length} commit(s)`, ...commits.map(c => `- ${c.subject} (${c.author})`));
    }
  }
  return lines.join("\n");
}

/** The dialog's body. Each `mine` entry is { name, loading | error | digest }, each `landed` one { name, branch, loading | error | commits }. */
export function digestHTML(since, mine, landed, nowMs) {
  return mineHTML(since, mine, nowMs) + landedHTML(landed, nowMs);
}

function mineHTML(since, mine, nowMs) {
  const loading = mine.filter(repo => repo.loading).length;
  const active = mine.filter(repo => repo.digest?.commits?.length);
  const count = active.reduce((sum, repo) => sum + repo.digest.commits.length, 0);
  const emails = [...new Set(mine.map(repo => repo.digest?.me).filter(Boolean))];
  const head = `<h3>Your commits since ${esc(dayLabel(since))} <small>${loading ? `reading ${loading} repo(s)…` : `${count} in ${active.length} repo(s)`}${
    emails.length ? ` · as ${esc(emails.join(", "))}` : ""}</small></h3>`;
  const groups = active.map(({ name, digest }) => `<section class="dgroup"><h4>${esc(name)}${digest.more ? " <small>(first 200)</small>" : ""}</h4>${
    digest.commits.map(c => commitRow(c, `<span class="branch other">⎇ ${esc(c.branch)}</span>`, nowMs)).join("")}</section>`);
  const quiet = (label, names, cls = "") => (names.length ? `<p class="pnote ${cls}">${label}: ${esc(names.join(", "))}</p>` : "");
  const done = mine.filter(repo => !repo.loading);
  const notes = [
    quiet("Nothing in", done.filter(repo => repo.digest?.me && !repo.digest.commits.length).map(repo => repo.name)),
    quiet("No git user.email set in", done.filter(repo => repo.digest && !repo.digest.me).map(repo => repo.name)),
    quiet("Could not read", done.filter(repo => repo.error).map(repo => `${repo.name} (${repo.error})`), "error"),
  ];
  const empty = !loading && !active.length ? `<p class="pnote">No commits of yours since then.</p>` : "";
  return `<section class="dsection">${head}${groups.join("")}${empty}${notes.join("")}</section>`;
}

function landedHTML(landed, nowMs) {
  const head = `<h3>Pulled in this session <small>commits that Pull, Morning sync or Update default brought in</small></h3>`;
  if (!landed.length) return `<section class="dsection">${head}<p class="pnote">Nothing pulled yet. Run Pull or Morning sync and it shows up here.</p></section>`;
  const groups = landed.map(repo => {
    const title = `<h4>${esc(repo.name)} <small>⎇ ${esc(repo.branch)}${repo.commits ? ` · ${repo.commits.length} commit(s)` : ""}</small></h4>`;
    if (repo.loading) return `<section class="dgroup">${title}<div class="spinner"></div></section>`;
    if (repo.error) return `<section class="dgroup">${title}<p class="pnote error">${esc(repo.error)}</p></section>`;
    return `<section class="dgroup">${title}${repo.commits.map(c => commitRow(c, `<span class="dauthor">${esc(c.author)}</span>`, nowMs)).join("")}</section>`;
  });
  return `<section class="dsection">${head}${groups.join("")}</section>`;
}

function commitRow(commit, extra, nowMs) {
  return `<div class="drow"><code>${esc(commit.short)}</code><span class="dsubject" title="${esc(commit.subject)}">${esc(commit.subject)}</span>${extra}<span class="dage">${timeAgo(commit.ts, nowMs)}</span></div>`;
}
