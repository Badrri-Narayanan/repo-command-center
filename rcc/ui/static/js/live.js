export const POLL_MS = 3000;

/** Compares the fingerprint each tile was drawn at with the server's latest ones (both: name → fingerprint). */
export function diffFingerprints(known, latest) {
  const added = Object.keys(latest).filter(name => !(name in known));
  const removed = Object.keys(known).filter(name => !(name in latest));
  const changed = Object.keys(latest).filter(name => name in known && known[name] !== latest[name]);
  return { added, removed, changed };
}

/**
 * Polls /api/fingerprints while the page is visible and refreshes only the tiles whose repo changed on disk,
 * such as a commit, stash or fetch made in a terminal. A repo appearing or disappearing reloads everything.
 * Repos with an operation running are left to the runner, which updates them when it finishes.
 */
export class LiveTiles {
  constructor(api, store, runner, { reload, visible = () => true, interval = POLL_MS, timers = globalThis } = {}) {
    Object.assign(this, { api, store, runner, reload, visible, interval, timers });
    this.checking = false;
  }

  start() {
    this.schedule();
  }

  schedule() {
    this.timers.clearTimeout(this.timer);
    this.timer = this.timers.setTimeout(() => this.tick(), this.interval);
  }

  /** Checks now, as when the tab becomes visible again, then goes back to the regular interval. */
  async tick() {
    if (this.visible()) await this.check();
    this.schedule();
  }

  async check() {
    if (this.checking || this.runner.loading) return;
    this.checking = true;
    try {
      const { repos } = await this.api.fingerprints();
      const { added, removed, changed } = diffFingerprints(this.known(), repos);
      if (added.length || removed.length) return await this.reload();
      const idle = changed.filter(name => !this.store.busy.has(name));
      await Promise.all(idle.map(name => this.runner.refresh(name)));
    } catch {
      // the server may have stopped; the next poll tries again
    } finally {
      this.checking = false;
    }
  }

  known() {
    return Object.fromEntries(this.store.names.map(name => [name, this.store.get(name)?.fingerprint]));
  }
}
