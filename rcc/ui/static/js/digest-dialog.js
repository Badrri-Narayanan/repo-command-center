import { digestHTML, digestText, lastWorkday } from "./digest.js";
import { copyText, runPool } from "./util.js";

const LOAD_CONCURRENCY = 10;
const LANDED_LIMIT = 200;
const COPIED_MS = 1500;

/** The standup digest: your commits in every repo since a date, and what pulls brought in this session. */
export class DigestDialog {
  constructor(dialog, { api, store }) {
    this.dialog = dialog;
    this.api = api;
    this.store = store;
    this.body = dialog.querySelector("#digestBody");
    this.since = dialog.querySelector("#digestSince");
    this.mine = [];
    this.landed = [];
  }

  get isOpen() {
    return this.dialog.open;
  }

  bind() {
    this.dialog.addEventListener("click", event => this.onClick(event));
    this.since.addEventListener("change", () => { if (this.since.value) this.loadMine(); });
  }

  /** `landed` maps a repo name to { between, branch }, from the activity of this session. */
  open(landed) {
    if (!this.since.value) this.since.value = lastWorkday(new Date(this.store.now()));
    if (!this.dialog.open) this.dialog.showModal();
    return Promise.all([this.loadMine(), this.loadLanded(landed)]);
  }

  async loadMine() {
    const since = this.since.value;
    this.mine = this.store.names.map(name => ({ name, loading: true }));
    this.render();
    await runPool(this.mine.map((entry, index) => ({ ...entry, index })), LOAD_CONCURRENCY, async ({ name, index }) => {
      let entry;
      try {
        entry = { name, digest: await this.api.explore("digest", name, { since }) };
      } catch (error) {
        entry = { name, error: error.message };
      }
      if (this.since.value === since) this.mine[index] = entry; // a newer date may have been picked meanwhile
      this.render();
    });
  }

  async loadLanded(landed) {
    this.landed = [...landed].map(([name, range]) => ({ name, ...range, loading: true }));
    this.render();
    await runPool(this.landed.map((entry, index) => ({ ...entry, index })), LOAD_CONCURRENCY, async ({ name, between, branch, index }) => {
      try {
        const log = await this.api.explore("log", name, { range: "between", between, limit: LANDED_LIMIT });
        this.landed[index] = { name, between, branch, commits: log.commits };
      } catch (error) {
        this.landed[index] = { name, between, branch, error: error.message };
      }
      this.render();
    });
  }

  render() {
    this.body.innerHTML = digestHTML(this.since.value, this.mine, this.landed, this.store.now());
  }

  async onClick(event) {
    if (event.target === this.dialog || event.target.closest("[data-close]")) return this.dialog.close();
    const copy = event.target.closest("#digestCopy");
    if (copy) {
      const copied = await copyText(digestText(this.since.value, this.mine, this.landed));
      copy.textContent = copied ? "Copied ✓" : "Clipboard blocked"; // the page's toast would sit behind this modal
      setTimeout(() => { copy.textContent = "Copy as text"; }, COPIED_MS);
    }
  }
}
