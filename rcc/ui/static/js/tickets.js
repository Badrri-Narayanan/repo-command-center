export const DEFAULT_TICKET_PATTERN = "[A-Z][A-Z0-9]+-\\d+";

/** The pattern from the config file, or the default when the browser can't use it. */
export function ticketRegex(pattern) {
  try {
    const regex = new RegExp(pattern || DEFAULT_TICKET_PATTERN);
    return regex.test("") ? new RegExp(DEFAULT_TICKET_PATTERN) : regex;
  } catch {
    return new RegExp(DEFAULT_TICKET_PATTERN);
  }
}

/** Upper-cased, so feat/off-12 and fix/OFF-12 land on the same ticket when the pattern allows both. */
export function ticketKey(branchName, regex) {
  const match = regex.exec(branchName);
  return match ? match[0].toUpperCase() : null;
}

export function ticketUrl(template, key) {
  return template ? template.replaceAll("{key}", encodeURIComponent(key)) : null;
}

/**
 * Groups every repo's branches by ticket key, newest activity first.
 * `entries` is [{ name, status, branches }], where branches come from /api/branches (newest first).
 * Each repo of a ticket gets `branch`: the one to switch to (see pickBranch).
 */
export function groupTickets(entries, regex) {
  const tickets = new Map();
  for (const { name, status, branches = [] } of entries) {
    for (const branch of branches) {
      const key = ticketKey(branch.name, regex);
      if (!key) continue;
      if (!tickets.has(key)) tickets.set(key, { key, ts: 0, repos: new Map() });
      const ticket = tickets.get(key);
      ticket.ts = Math.max(ticket.ts, branch.ts || 0);
      if (!ticket.repos.has(name)) ticket.repos.set(name, { name, status, branches: [] });
      ticket.repos.get(name).branches.push(branch);
    }
  }
  return [...tickets.values()]
    .map(ticket => ({
      key: ticket.key,
      ts: ticket.ts,
      repos: [...ticket.repos.values()]
        .map(repo => ({ ...repo, branch: pickBranch(repo) }))
        .sort((a, b) => a.name.localeCompare(b.name)),
    }))
    .sort((a, b) => b.ts - a.ts || a.key.localeCompare(b.key));
}

/** The branch a repo is on if it's one of them, else the newest local one, else the newest remote one. */
export function pickBranch(repo) {
  return repo.branches.find(b => b.local && b.name === repo.status?.branch)
    ?? repo.branches.find(b => b.local)
    ?? repo.branches[0];
}

export const isCheckedOut = repo => repo.status?.branch === repo.branch.name && !repo.status?.detached;

/** Matches the ticket key, a repo name or a branch name. */
export function filterTickets(tickets, query) {
  const needle = query.trim().toLowerCase();
  if (!needle) return tickets;
  return tickets.filter(ticket => ticket.key.toLowerCase().includes(needle)
    || ticket.repos.some(repo => repo.name.toLowerCase().includes(needle)
      || repo.branches.some(b => b.name.toLowerCase().includes(needle))));
}

/** What "Switch" does: each repo not already there goes to its own branch for this ticket. */
export function switchPlan(ticket) {
  const pending = ticket.repos.filter(repo => !isCheckedOut(repo));
  return { names: pending.map(repo => repo.name), branchFor: Object.fromEntries(pending.map(repo => [repo.name, repo.branch.name])) };
}
