import { forgeLinks } from "./forge.js";
import { isDirty } from "./model.js";
import { isCheckedOut, switchPlan, ticketUrl } from "./tickets.js";
import { esc, timeAgo } from "./util.js";

/**
 * The ticket view: one row per ticket key found in branch names, newest activity first.
 * `board` is { tickets, loading, failed, pattern, url, query, editors, nowMs }.
 */
export function ticketBoardHTML(board) {
  if (board.loading) return `<div class="empty">Reading the branches of ${board.loading} repo(s)…</div>`;
  const failed = board.failed.length
    ? `<p class="tnote error" title="${esc(board.failed.join(", "))}">Couldn't read the branches of ${board.failed.length} repo(s).</p>` : "";
  if (!board.tickets.length) return failed + emptyHTML(board);
  const rows = board.tickets.map(ticket => ticketRowHTML(ticket, board)).join("");
  return `${failed}<table class="tickets">
    <thead><tr><th>Ticket</th><th>Repos and branches</th><th>Last commit</th><th></th></tr></thead>
    <tbody>${rows}</tbody></table>`;
}

function emptyHTML(board) {
  if (board.query) return `<div class="empty">No tickets match “${esc(board.query)}”.</div>`;
  return `<div class="empty">No branch names contain a ticket key (pattern <code>${esc(board.pattern)}</code>).<br>
    Set <code>"ticketPattern"</code> in <code>~/.repo-command-center.json</code> if your keys look different; see the README.</div>`;
}

export function ticketRowHTML(ticket, board) {
  const key = esc(ticket.key);
  const url = ticketUrl(board.url, ticket.key);
  const title = url ? `<a href="${esc(url)}" target="_blank" rel="noopener">${key} ↗</a>` : key;
  const repos = ticket.repos.map(repo => repoLineHTML(repo)).join("");
  return `<tr data-ticket="${key}"><td class="tkey">${title}<small>${ticket.repos.length} repo(s)</small></td>
    <td>${repos}</td><td class="tage">${timeAgo(ticket.ts, board.nowMs)}</td>
    <td class="tactions">${actionsHTML(ticket, board.editors)}</td></tr>`;
}

export function repoLineHTML(repo) {
  const { branch, status } = repo;
  const here = isCheckedOut(repo);
  const others = repo.branches.length > 1
    ? `<small title="${esc(repo.branches.map(b => b.name).join("\n"))}">+${repo.branches.length - 1} more</small>` : "";
  return `<div class="trepo"><b>${esc(repo.name)}</b>
    <span class="branch ${here ? "default" : "other"}" title="${here ? "Checked out" : "Not checked out"}">${here ? "● " : ""}⎇ ${esc(branch.name)}</span>${others}
    ${branchBadges(branch, here && isDirty(status)).join("")}${prLink(status, branch)}</div>`;
}

export function branchBadges(branch, dirty) {
  if (!branch.local) return [`<span class="badge" title="Only on origin: switching creates a local branch">remote only</span>`];
  return [
    branch.gone && `<span class="badge behind" title="Deleted on the remote, as after a merge">remote deleted</span>`,
    !branch.gone && !branch.upstream && `<span class="badge" title="Never pushed">not pushed</span>`,
    branch.behind && `<span class="badge behind" title="Behind ${esc(branch.upstream)}">↓ ${branch.behind}</span>`,
    branch.ahead && `<span class="badge ahead" title="Not pushed to ${esc(branch.upstream)}">↑ ${branch.ahead}</span>`,
    dirty && `<span class="badge dirty" title="Uncommitted changes on this branch">± uncommitted</span>`,
  ].filter(Boolean);
}

function prLink(status, branch) {
  const link = status?.web ? forgeLinks(status.web, branch.name).find(l => l.label.endsWith("for this branch")) : null;
  return link ? `<a class="tpr" href="${esc(link.url)}" target="_blank" rel="noopener" title="${esc(link.label)}">PR ↗</a>` : "";
}

function actionsHTML(ticket, editors) {
  const key = esc(ticket.key);
  const pending = switchPlan(ticket).names.length;
  const open = editors.map(o =>
    `<button class="icon" data-topen="${esc(o.id)}" data-ticket="${key}" title="Open these repos in ${esc(o.label)}">${esc(o.short)}</button>`).join("");
  return `<button class="btn primary" data-tswitch="${key}" ${pending ? "" : "disabled"}
      title="${pending ? `Switch ${pending} repo(s) to their ${key} branch` : "Every repo is already on it"}">${pending ? `Switch ${pending}` : "All on it"}</button>
    <button class="btn" data-tselect="${key}" title="Select these repos on the dashboard">Select</button>${open}`;
}
