import { choicesByRepo, deleteLabel, pruneGroupsHTML } from "./prune-view.js";
import { runPool } from "./util.js";

const LOAD_CONCURRENCY = 6;

/** The prune preview dialog: lists prunable branches per repo, then deletes only the ticked ones. */
export class PruneDialog {
  constructor(dialog, { api, runner, store }) {
    this.dialog = dialog;
    this.api = api;
    this.runner = runner;
    this.store = store;
    this.body = dialog.querySelector("#pruneBody");
    this.go = dialog.querySelector("#pruneGo");
    this.names = [];
    this.groups = [];
  }

  get isOpen() {
    return this.dialog.open;
  }

  bind() {
    this.dialog.addEventListener("click", event => this.onClick(event));
    this.dialog.addEventListener("change", () => this.updateButton());
  }

  open(names) {
    this.names = names;
    if (!this.dialog.open) this.dialog.showModal();
    return this.load();
  }

  async load() {
    this.groups = this.names.map(name => ({ name, loading: true }));
    this.render();
    await runPool(this.names.map((name, index) => ({ name, index })), LOAD_CONCURRENCY, async ({ name, index }) => {
      try {
        this.groups[index] = { name, ...(await this.api.prunable(name)) };
      } catch (error) {
        this.groups[index] = { name, error: error.message };
      }
      this.render();
    });
  }

  render() {
    this.body.innerHTML = pruneGroupsHTML(this.groups, this.store.now());
    this.updateButton();
  }

  checked() {
    return [...this.body.querySelectorAll(".pchk:checked")].map(box => ({ repo: box.dataset.repo, branch: box.dataset.branch }));
  }

  updateButton() {
    const count = this.checked().length;
    this.go.textContent = deleteLabel(count);
    this.go.disabled = count === 0;
  }

  async onClick(event) {
    if (event.target === this.dialog || event.target.closest("[data-close]")) return this.dialog.close();
    if (event.target.closest("[data-fetch]")) {
      await this.runner.run("fetch", this.names);
      return this.load();
    }
    if (event.target.closest("#pruneGo")) return this.submit();
  }

  submit() {
    const choices = choicesByRepo(this.checked());
    this.dialog.close();
    return this.runner.run("prune", Object.keys(choices), name => ({ branches: choices[name] }));
  }
}
