import { filterTickets, groupTickets, switchPlan, ticketRegex } from "./tickets.js";
import { ticketBoardHTML } from "./tickets-view.js";
import { runPool } from "./util.js";

const LOAD_CONCURRENCY = 10;

/** The Tickets view: reads every repo's branches, groups them by ticket key, and acts on a ticket's repos. */
export class TicketBoard {
  constructor(el, { api, store, runner, onSelect }) {
    this.el = el;
    this.api = api;
    this.store = store;
    this.runner = runner;
    this.onSelect = onSelect;
    this.isOpen = false;
    this.branches = new Map();
    this.failed = new Set();
    this.loading = 0;
    this.shown = [];
  }

  bind() {
    this.el.addEventListener("click", event => this.onClick(event));
  }

  open() {
    this.isOpen = true;
    this.el.hidden = false;
    return this.load();
  }

  close() {
    this.isOpen = false;
    this.el.hidden = true;
  }

  async load() {
    this.branches.clear();
    this.failed.clear();
    this.loading = this.store.names.length;
    this.render();
    await this.readBranches(this.store.names);
    this.loading = 0;
    this.render();
  }

  /** After a switch: a remote-only branch is now local, so those repos are read again. */
  async reread(names) {
    await this.readBranches(names);
    this.render();
  }

  readBranches(names) {
    return runPool(names, LOAD_CONCURRENCY, async name => {
      try {
        this.branches.set(name, (await this.api.branches(name)).branches);
        this.failed.delete(name);
      } catch {
        this.branches.delete(name);
        this.failed.add(name);
      }
    });
  }

  tickets() {
    const entries = this.store.names.filter(name => this.branches.has(name))
      .map(name => ({ name, status: this.store.get(name), branches: this.branches.get(name) }));
    return groupTickets(entries, ticketRegex(this.store.tickets.pattern));
  }

  render() {
    if (!this.isOpen) return;
    this.shown = this.loading ? [] : filterTickets(this.tickets(), this.store.query);
    this.el.innerHTML = ticketBoardHTML({
      tickets: this.shown, loading: this.loading, failed: [...this.failed], query: this.store.query,
      pattern: ticketRegex(this.store.tickets.pattern).source, url: this.store.tickets.url,
      editors: this.store.openers.filter(o => o.kind === "editor"), nowMs: this.store.now(),
    });
  }

  async onClick(event) {
    const button = event.target.closest("button");
    if (!button || button.disabled) return;
    const { tswitch, tselect, topen, ticket: key } = button.dataset;
    const ticket = this.shown.find(t => t.key === (tswitch || tselect || key));
    if (!ticket) return;
    const names = ticket.repos.map(repo => repo.name);
    if (tswitch) {
      const plan = switchPlan(ticket);
      await this.runner.run("checkout", plan.names, name => ({ branch: plan.branchFor[name] }));
      return this.reread(plan.names);
    }
    if (tselect) return this.onSelect(names);
    if (topen) return this.runner.run(`open_${topen}`, names);
  }
}
