import { esc, timeAgo } from "./util.js";

const REASONS = {
  merged: `<span class="badge clean" title="Fully merged into the default branch: deleted with git branch -d">merged</span>`,
  gone: `<span class="badge behind" title="Its upstream was deleted on the remote (as after a squash or rebase merge): deleted with git branch -D">remote deleted</span>`,
};

/** The prune preview: one section per repo, one checkbox per prunable branch, all ticked to start with. */
export function pruneGroupsHTML(groups, nowMs) {
  return groups.map(group => groupHTML(group, nowMs)).join("");
}

function groupHTML(group, nowMs) {
  const name = esc(group.name);
  const head = (detail = "") => `<h3>${name}${detail ? ` <small>${detail}</small>` : ""}</h3>`;
  if (group.loading) return `<section class="pgroup">${head()}<div class="spinner"></div></section>`;
  if (group.error) return `<section class="pgroup">${head()}<p class="pnote error">${esc(group.error)}</p></section>`;
  const detail = `default ${esc(group.default)} · fetched ${timeAgo(group.fetchedAt, nowMs)}`;
  const rows = group.branches.map(branch => rowHTML(group, branch)).join("");
  return `<section class="pgroup">${head(detail)}${rows || `<p class="pnote">Nothing to prune.</p>`}</section>`;
}

function rowHTML(group, branch) {
  const warning = branch.unmerged
    ? `<span class="pwarn" title="These commits are not on ${esc(group.default)} by hash. Normal after a squash or rebase merge.">${branch.unmerged} commit(s) not on ${esc(group.default)}</span>`
    : "";
  return `<label class="prow"><input type="checkbox" class="pchk" data-repo="${esc(group.name)}" data-branch="${esc(branch.name)}" checked>
    <code>${esc(branch.name)}</code>${REASONS[branch.reason] || ""}${warning}
    <span class="pmeta" title="${esc(branch.subject)}">${esc(branch.subject)} · ${esc(branch.rel)}</span></label>`;
}

export function deleteLabel(count) {
  return count === 1 ? "Delete 1 branch" : `Delete ${count} branches`;
}

/** [{repo, branch}] → { repo: [branch, …] }, in the order given. */
export function choicesByRepo(picks) {
  const byRepo = {};
  for (const { repo, branch } of picks) (byRepo[repo] ||= []).push(branch);
  return byRepo;
}
