import { combineLanded } from "./digest.js";
import { DigestDialog } from "./digest-dialog.js";
import { HelpDialog } from "./help.js";
import { Inspector } from "./inspector.js";
import { LiveTiles } from "./live.js";
import { Popover } from "./popover.js";
import { PruneDialog } from "./prune.js";
import { OperationRunner } from "./runner.js";
import { TicketBoard } from "./ticket-board.js";
import { COPY_BLOCKED, copyText, esc, homeRelative } from "./util.js";
import * as view from "./view.js";

const TOAST_MS = 4000;
const LOG_LIMIT = 400;
const REFRESH_ON_FOCUS_AFTER_MS = 30000;
const ROOT_PICKER_WIDTH = 460;

/** Connects the store, runner and HTML views to the page: rendering and every DOM event. */
export class Dashboard {
  constructor(doc, { store, api, prefs }) {
    this.doc = doc;
    this.store = store;
    this.api = api;
    this.els = this.findElements(doc);
    this.popover = new Popover(this.els.popover);
    this.help = new HelpDialog(this.els.help, this.els.helpAgain, prefs);
    this.runner = new OperationRunner(api, store, {
      changed: name => {
        if (name) this.updateTile(name);
        else this.render();
        this.board.render();
      },
      logged: entry => this.log(entry),
      confirm: message => confirm(message),
      notify: message => this.toast(message),
    });
    this.inspector = new Inspector(this.els.inspector, { api, store, runner: this.runner });
    this.pruneDialog = new PruneDialog(this.els.prune, { api, store, runner: this.runner });
    this.digest = new DigestDialog(this.els.digest, { api, store });
    this.landed = new Map();
    this.board = new TicketBoard(this.els.tickets, { api, store, runner: this.runner, onSelect: names => this.selectFromTicket(names) });
    this.undoable = new Map();
    this.undoSeq = 0;
    this.live = new LiveTiles(api, store, this.runner, {
      reload: () => this.reload(),
      visible: () => doc.visibilityState === "visible",
    });
  }

  findElements(doc) {
    const ids = ["grid", "chips", "q", "sort", "selAll", "selCount", "bulk", "root", "refreshAll", "fetchAll",
      "popover", "toast", "logList", "logLast", "help", "helpBtn", "helpAgain", "inspector", "prune", "tickets", "ticketsBtn", "digest", "digestBtn"];
    return Object.fromEntries(ids.map(id => [id, doc.getElementById(id)]));
  }

  start() {
    this.els.sort.value = this.store.sort;
    this.bindEvents();
    this.help.bind();
    this.inspector.bind();
    this.pruneDialog.bind();
    this.board.bind();
    this.digest.bind();
    this.help.openOnFirstVisit();
    this.reload();
    this.live.start();
  }

  reload() {
    return this.runner.loadAll().then(() => this.board.isOpen && this.board.load()).catch(error => {
      this.els.grid.innerHTML = `<div class="empty">Failed to load: ${esc(error.message)}</div>`;
    });
  }

  render() {
    const visible = this.store.visible();
    this.els.grid.innerHTML = visible.length
      ? visible.map(status => view.tileHTML(status, this.store)).join("")
      : view.emptyStateHTML(this.store);
    this.renderChrome();
  }

  updateTile(name) {
    const tile = this.els.grid.querySelector(`[data-name="${CSS.escape(name)}"]`);
    if (tile) tile.outerHTML = view.tileHTML(this.store.get(name), this.store);
    this.renderChrome();
  }

  renderChrome() {
    const { checked, indeterminate, count } = this.store.selectionState();
    this.els.chips.innerHTML = view.chipsHTML(this.store.filterChips());
    Object.assign(this.els.selAll, { checked, indeterminate });
    this.els.selCount.textContent = count;
    this.els.bulk.querySelectorAll(".btn").forEach(button => { button.disabled = count === 0; });
    this.renderRoot();
  }

  renderRoot() {
    const { root, home, names } = this.store;
    this.els.root.textContent = `${homeRelative(root, home)} · ${names.length} repos`;
    this.els.root.title = `${root}: click to change folder`;
  }

  log(entry) {
    if (entry.data?.landed) this.landed.set(entry.name, combineLanded(this.landed.get(entry.name), entry.data.landed));
    const item = this.doc.createElement("li");
    item.className = entry.kind;
    item.innerHTML = view.logEntryHTML(entry, this.store.opLabel(entry.op), new Date().toLocaleTimeString(), this.undoIdFor(entry));
    this.els.logList.prepend(item);
    while (this.els.logList.children.length > LOG_LIMIT) this.els.logList.lastChild.remove();
    this.els.logLast.textContent = `— ${entry.name}: ${entry.message}`;
  }

  /** A prune that deleted something can be undone from its log entry. */
  undoIdFor(entry) {
    const deleted = entry.op === "prune" ? entry.data?.deleted : null;
    if (!deleted?.length) return null;
    const id = ++this.undoSeq;
    this.undoable.set(String(id), { name: entry.name, branches: deleted });
    return id;
  }

  undo(button) {
    const target = this.undoable.get(button.dataset.undo);
    if (!target) return;
    this.undoable.delete(button.dataset.undo);
    button.disabled = true;
    this.run("restore_branches", [target.name], { branches: target.branches });
  }

  toast(message) {
    this.els.toast.textContent = message;
    this.els.toast.hidden = false;
    clearTimeout(this.toastTimer);
    this.toastTimer = setTimeout(() => { this.els.toast.hidden = true; }, TOAST_MS);
  }

  run(op, names, extra) {
    return this.runner.run(op, names, extra);
  }

  async showBranches(anchor, name) {
    this.popover.open(anchor, view.BRANCH_PICKER_HTML);
    const input = this.popover.find(".pop-filter");
    const list = this.popover.find(".pop-list");
    input.focus();
    try {
      const { current, branches } = await this.api.branches(name);
      const draw = () => { list.innerHTML = view.branchListHTML(branches, current, input.value); };
      draw();
      this.popover.place();
      input.oninput = draw;
      input.onkeydown = event => { if (event.key === "Enter") this.popover.find("[data-branch]")?.click(); };
      this.popover.onClick(event => this.pickBranch(event, name));
    } catch (error) {
      list.innerHTML = `<div class="muted">${esc(error.message)}</div>`;
    }
  }

  pickBranch(event, name) {
    const item = event.target.closest("[data-branch]");
    if (!item) return;
    this.popover.close();
    this.run("checkout", [name], { branch: item.dataset.branch });
  }

  showMore(anchor, names, status = null) {
    this.popover.open(anchor, view.moreMenuHTML(this.store.openers, status, this.store.commands));
    this.popover.onClick(event => this.onMoreItem(event, names, status));
  }

  async onMoreItem(event, names, status) {
    const item = event.target.closest("button");
    if (!item) return;
    this.popover.close();
    const { op, copy, url, inspect, prune } = item.dataset;
    if (inspect) return this.inspect(names[0], inspect);
    if (prune) return this.pruneDialog.open(names);
    if (op === "refresh") return this.runner.refresh(names[0]);
    if (op) return this.run(op, names);
    if (copy) await this.copyPath(status.path);
    if (url) window.open(url, "_blank", "noopener");
  }

  async copyPath(path) {
    this.toast(await copyText(path) ? "Path copied" : COPY_BLOCKED);
  }

  showCheckout(anchor) {
    this.popover.open(anchor, view.checkoutFormHTML(this.store.selected.size));
    const input = this.popover.find(".pop-filter");
    input.focus();
    const submit = () => {
      const branch = input.value.trim();
      if (!branch) return;
      this.popover.close();
      this.run("checkout", [...this.store.selected], { branch });
    };
    this.popover.find("#doCheckout").onclick = submit;
    input.onkeydown = event => { if (event.key === "Enter") submit(); };
  }

  showRootPicker(anchor) {
    const { root, depth } = this.store;
    this.popover.open(anchor, view.rootPickerHTML(root, depth, this.store.recentRoots()), ROOT_PICKER_WIDTH);
    const input = this.popover.find(".pop-filter");
    input.focus();
    input.select();
    const open = path => this.changeRoot(path, Number(this.popover.find("#depthSel").value));
    this.popover.find("#goRoot").onclick = () => open(input.value.trim());
    input.onkeydown = event => { if (event.key === "Enter") open(input.value.trim()); };
    this.popover.onClick(event => {
      const recent = event.target.closest("[data-root]");
      if (recent) open(recent.dataset.root);
    });
  }

  async changeRoot(path, depth) {
    try {
      await this.api.changeRoot(path, depth);
      this.popover.close();
      this.store.reset();
      this.landed.clear();
      await this.reload();
    } catch (error) {
      this.toast(error.message);
    }
  }

  bindEvents() {
    const { els, store } = this;
    els.grid.addEventListener("click", event => this.onTileClick(event));
    els.grid.addEventListener("dblclick", event => this.onTileDoubleClick(event));
    els.chips.addEventListener("click", event => this.onChipClick(event));
    els.q.addEventListener("input", event => { store.query = event.target.value; this.render(); this.board.render(); });
    els.ticketsBtn.addEventListener("click", () => this.toggleTickets());
    els.digestBtn.addEventListener("click", () => this.openDigest());
    els.sort.addEventListener("change", event => { store.setSort(event.target.value); this.render(); });
    els.selAll.addEventListener("change", event => this.selectVisible(event.target.checked));
    els.refreshAll.addEventListener("click", () => this.reload());
    els.fetchAll.addEventListener("click", () => this.run("fetch", store.names));
    els.root.addEventListener("click", event => this.showRootPicker(event.currentTarget));
    els.bulk.addEventListener("click", event => this.onBulkClick(event));
    els.helpBtn.addEventListener("click", () => this.openHelp());
    els.logList.addEventListener("click", event => {
      const button = event.target.closest("[data-undo]");
      if (button) this.undo(button);
    });
    this.doc.addEventListener("click", event => this.closePopoverOnOutsideClick(event));
    this.doc.addEventListener("keydown", event => this.onKey(event));
    this.doc.addEventListener("visibilitychange", () => { if (this.doc.visibilityState === "visible") this.live.tick(); });
    // plain file edits change nothing under .git, so the live poll misses them; a full reload on focus catches them
    window.addEventListener("focus", () => { if (store.needsRefresh(REFRESH_ON_FOCUS_AFTER_MS)) this.reload(); });
  }

  onTileClick(event) {
    const tile = event.target.closest(".tile");
    const control = event.target.closest("button, input.sel, [data-inspect]");
    if (!tile || !control) return;
    const name = tile.dataset.name;
    if (control.dataset.inspect) return this.inspect(name, control.dataset.inspect);
    if (control.matches("input.sel")) {
      this.store.toggleSelected(name, control.checked);
      return this.updateTile(name);
    }
    if (control.dataset.op) return this.run(control.dataset.op, [name]);
    this.onTileAction(control.dataset.act, control, name);
  }

  inspect(name, target) {
    const [tab, option] = target.split(":");
    this.popover.close();
    this.inspector.open(name, tab, option);
  }

  onTileAction(action, control, name) {
    const status = this.store.get(name);
    if (action === "pin") {
      this.store.togglePin(name);
      this.render();
    } else if (action === "branches") this.showBranches(control, name);
    else if (action === "more") this.showMore(control, [name], status);
    else if (action === "web") window.open(status.web, "_blank", "noopener");
  }

  onTileDoubleClick(event) {
    const tile = event.target.closest(".tile");
    if (!tile || event.target.closest("button, input")) return;
    this.store.toggleSelected(tile.dataset.name);
    this.updateTile(tile.dataset.name);
  }

  onChipClick(event) {
    const chip = event.target.closest("[data-filter]");
    if (!chip) return;
    this.store.setFilter(chip.dataset.filter);
    this.render();
  }

  onBulkClick(event) {
    const button = event.target.closest("[data-bulk]");
    if (!button || button.disabled) return;
    const names = [...this.store.selected];
    if (button.dataset.bulk === "checkout") return this.showCheckout(button);
    if (button.dataset.bulk === "more") return this.showMore(button, names);
    this.run(button.dataset.bulk, names);
  }

  openDigest() {
    this.popover.close();
    return this.digest.open(this.landed);
  }

  /** Swaps the tile grid for the Tickets view and back. Search and the bulk bar work in both. */
  toggleTickets(open = !this.board.isOpen) {
    this.popover.close();
    this.doc.body.classList.toggle("tickets-mode", open);
    this.els.ticketsBtn.setAttribute("aria-pressed", String(open));
    if (open) return this.board.open();
    this.board.close();
    this.render();
  }

  selectFromTicket(names) {
    this.store.selected.clear();
    this.store.setSelected(names, true);
    this.store.setFilter("selected");
    this.toggleTickets(false);
  }

  selectVisible(selected) {
    this.store.setSelected(this.store.visible().map(status => status.name), selected);
    this.render();
  }

  closePopoverOnOutsideClick(event) {
    const outside = !this.popover.contains(event.target) && !event.target.closest("[data-pop]");
    if (this.popover.isOpen && outside) this.popover.close();
  }

  openHelp(tab) {
    this.popover.close();
    this.help.open(tab);
  }

  onKey(event) {
    if (this.help.isOpen || this.inspector.isOpen || this.pruneDialog.isOpen || this.digest.isOpen) return;
    const typing = event.target.matches("input, select, textarea");
    if (event.key === "Escape") return this.onEscape(event, typing);
    if (typing || event.metaKey || event.ctrlKey || event.altKey) return;
    const shortcuts = {
      "?": () => this.openHelp(),
      "/": () => { event.preventDefault(); this.els.q.focus(); },
      a: () => this.selectVisible(true),
      r: () => this.reload(),
      t: () => this.toggleTickets(),
      d: () => this.openDigest(),
    };
    shortcuts[event.key]?.();
  }

  onEscape(event, typing) {
    if (this.popover.isOpen) return this.popover.close();
    if (typing) return event.target.blur();
    this.store.selected.clear();
    this.render();
  }
}
