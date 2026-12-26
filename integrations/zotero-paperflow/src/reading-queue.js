/* One queue per Vault. The caller owns the timer, the Reader and all network I/O. */
"use strict";

(() => {
  const statuses = new Set(["downloading", "returning", "queued", "preparing", "retrying", "waiting", "review", "failed", "cancelled", "done"]);
  const providers = new Set(["chatgpt-web", "gemini-web", "deepseek-web"]);
  const maxJobs = 256, maxHistory = 32;
  const messages = {
    offline: "暂时无法连接，稍后会自动重试。",
    failed: "准备未完成，请核对论文、PDF 和网页连接后重试。",
    review: "可能已经发送，请核对 GPT Pro 历史。重试只会再次核对。",
    waiting: "已尝试发送，正在等待精读回执。",
    cancelled: "已停止跟踪，已发出的消息无法撤回。",
    modeChanged: "已切换自动精读设置，原任务已取消。",
    downloading: "下载完成后会自动核对文件并继续精读。",
    returning: "当前论文已切换，回到这份 PDF 后将重新核对并继续。",
  };
  const errors = {
    fulltext: "请在 GPT Pro 侧栏选择「PDF 全文」。",
    connector: "请启用 GPT Pro 浏览器扩展并连接目标网站。",
    draft: "GPT Pro 仍有草稿，请先处理已有输入。",
    "pdf-changed": "论文或 PDF 版本已改变，请核对后重新加入队列。",
    "no-pdf": "请下载这篇论文的 PDF，再重试。",
    history: "请先核对 GPT Pro 的历史记录与本篇对话。",
    core: "请检查 PaperFlow Core 是否已启动并连接到当前论文库。",
    "selection-changed": "当前论文已切换，请回到目标 PDF。",
    busy: "GPT Pro 正在处理其他请求，请等待本轮结束。",
    provider: "请检查 GPT Pro 连接的网站是否与任务一致。",
    disabled: "请核对自动精读的授权和触发方式。",
    mapping: "请核对 Zotero 条目与论文库的关联。",
    unsupported: "当前版本不支持自动提交，请改用手动精读。",
  };
  const awaiting = job => job.status === "waiting" || job.status === "review";
  const queued = job => job.status === "queued" || job.status === "retrying";
  const terminal = job => ["done", "cancelled", "failed"].includes(job.status);
  const revoked = job => job.status === "cancelled" && !job.sentAt && job.origin !== "manual" &&
    job.reason === messages.modeChanged;
  const samePaper = (left, right) => left.uid === right.uid && left.sha256 === right.sha256;
  const sameFile = (a, b) => a.libraryID === b.libraryID && a.itemKey === b.itemKey &&
    a.attachmentKey === b.attachmentKey && a.uid === b.uid;
  const retryDelay = attempts => Math.min(300_000, 5000 * 2 ** Math.min(6, attempts - 1));
  const natural = value => Number.isSafeInteger(value) && value >= 0;

  // Never serialize an input object, a dispatch result or an exception. They
  // may contain a prompt, a reply, credentials or an absolute attachment path.
  function identity(input, download = false) {
    const { uid, sha256, itemKey, attachmentKey, libraryID, provider,
      sourceVersion = 1, origin = "manual", baseline = "", requireCurrent = false } = input;
    const validKey = key => typeof key === "string" && /^[a-z0-9_-]{1,80}$/i.test(key);
    if (typeof uid !== "string" || !/^[^\s\0]{1,300}$/.test(uid) ||
        typeof sha256 !== "string" || (download ? sha256 !== "" || origin !== "collect" : !/^[a-f0-9]{64}$/i.test(sha256)) ||
        typeof requireCurrent !== "boolean" ||
        !validKey(itemKey) || !validKey(attachmentKey) || !natural(libraryID) || !libraryID ||
        !natural(sourceVersion) || !sourceVersion || !providers.has(provider) ||
        !["manual", "open", "collect"].includes(origin) ||
        typeof baseline !== "string" || !/^[a-z0-9:._+| -]{0,256}$/i.test(baseline)) {
      throw Error("精读任务的论文、附件或服务标识无效。");
    }
    return { uid, sha256: sha256.toLowerCase(), itemKey, attachmentKey, libraryID,
      provider, sourceVersion, origin, baseline, requireCurrent };
  }

  // Keep explicit opt-outs after their visible history row expires. These
  // are never scheduled and have no retry ID, prompt, timestamps other than
  // the send marker or details of the cancelled operation.
  function guard({ uid, sha256, itemKey, libraryID, attachmentKey, origin, provider, sentAt }) {
    return { uid, sha256, itemKey, libraryID, attachmentKey, origin, provider, sentAt, status: "cancelled" };
  }

  function restore(raw) {
    if (!raw) return { version: 1, paused: false, sequence: 0, jobs: [], guards: [] };
    const { version, paused, sequence, jobs, guards = [] } = JSON.parse(raw);
    const invalid = () => { throw Error("精读队列状态无效，已停止自动发送。"); };
    if (version !== 1 || typeof paused !== "boolean" || !natural(sequence) || !Array.isArray(jobs) || !Array.isArray(guards)) invalid();
    const ids = new Set(), papers = new Set();
    const restored = jobs.map(saved => {
      const { id, status, reason, attempts, sentAt, nextAt, reanalyze } = saved;
      // An attachment without a digest can only wait for a local file. It
      // must never enter the regular dispatch path until the bytes are read.
      const download = status === "downloading" || status === "cancelled" && saved.sha256 === "";
      const paper = identity(saved, download);
      const key = paper.uid + "\0" + (download ? "file:" + paper.attachmentKey : paper.sha256);
      if (!natural(id) || !id || id > sequence || ids.has(id) || papers.has(key) ||
          !statuses.has(status) || !natural(attempts) || !natural(sentAt) || !natural(nextAt) ||
          typeof reanalyze !== "boolean" || (reanalyze && paper.origin !== "manual") ||
          (sentAt && (download || !awaiting(saved) && status !== "done" && status !== "cancelled"))) invalid();
      ids.add(id);
      papers.add(key);
      // The send marker is durable before dispatch may touch the web page.
      // Only a preparation that never reached that marker is safe to restart.
      if (status === "failed" && reason === errors["selection-changed"] && paper.origin === "open") {
        return { ...paper, id, reanalyze, status: "returning", requireCurrent: true,
          reason: messages.returning, attempts, sentAt, nextAt: 0 };
      }
      return { ...paper, id, reanalyze, status: status === "preparing" ? "queued" : status,
        reason: Object.values(messages).includes(reason) || Object.values(errors).includes(reason) ? reason : "",
        attempts, sentAt, nextAt };
    });
    if (restored.filter(awaiting).length > 1) invalid();
    const protectedJobs = guards.map(saved => {
      const download = saved.sha256 === "";
      const paper = identity(saved, download);
      const key = paper.uid + "\0" + (download ? "file:" + paper.attachmentKey : paper.sha256);
      if (papers.has(key) || !natural(saved.sentAt) || (saved.sentAt && download)) invalid();
      papers.add(key);
      return guard({ ...paper, sentAt: saved.sentAt });
    });
    return { version, paused, sequence, jobs: restored, guards: protectedJobs };
  }

  class PaperFlowReadingQueue {
    constructor({ read, write, dispatch, download, reconcile, onChange, now = Date.now, reviewAfterMs = 15 * 60_000 }) {
      this.read = read;
      this.write = write;
      this.dispatch = dispatch;
      this.download = download;
      this.reconcile = reconcile;
      this.onChange = onChange;
      this.now = now;
      this.reviewAfterMs = reviewAfterMs;
      this.raw = read() ?? "";
      this.state = restore(this.raw);
    }

    snapshot() {
      return { paused: this.state.paused, jobs: this.state.jobs.map(job => ({ ...job })),
        guards: this.state.guards.map(entry => ({ ...entry })) };
    }

    _commit(changes) {
      if (this.closed || (this.read() ?? "") !== this.raw) throw Error("精读队列已关闭或变更，请重新读取。");
      const next = { ...this.state, ...changes };
      const history = next.jobs.filter(job => job.status === "done" || job.status === "cancelled");
      const active = next.jobs.length - history.length;
      if (active > maxJobs) throw Error("精读队列已满，请先完成已有任务再添加。");
      const excess = history.length - Math.min(maxHistory, maxJobs - active);
      if (excess > 0) {
        const expired = new Set(history.sort((a, b) => a.id - b.id).slice(0, excess));
        next.jobs = next.jobs.filter(job => !expired.has(job));
        const stops = [...expired].filter(job => job.status === "cancelled" && !revoked(job));
        next.guards = [...next.guards, ...stops.map(guard)];
      }
      const raw = JSON.stringify(next);
      if (this.write(raw) === false || this.read() !== raw) throw Error("精读队列未能保存，请检查 Zotero 偏好设置。");
      this.raw = raw;
      this.state = next;
      if (this.onChange) {
        // Rendering must never interrupt a send between its marker and the click.
        Promise.resolve().then(() => !this.closed && this.onChange(this.snapshot())).catch(() => {});
      }
    }

    _find(id) { return this.state.jobs.find(job => job.id === id); }

    _change(id, status, reason = "", extra = {}) {
      this._commit({ jobs: this.state.jobs.map(job => job.id === id
        ? { ...job, status, reason, nextAt: 0, ...extra } : job) });
      return true;
    }

    waitForDownload(input) {
      const paper = identity({ ...input, sha256: "" }, true);
      const existing = this.state.jobs.find(job => sameFile(job, paper) && (!job.sha256 || !terminal(job))) ||
        this.state.guards.find(job => !job.sha256 && sameFile(job, paper));
      if (existing && !revoked(existing)) return { added: false, job: { ...existing } };
      const id = this.state.sequence + 1;
      const job = { ...paper, id, reanalyze: false, status: "downloading", reason: messages.downloading,
        attempts: 0, nextAt: this.now() + 5000, sentAt: 0 };
      this._commit({ sequence: id, jobs: [...this.state.jobs.filter(entry => entry !== existing), job] });
      return { added: true, job: { ...job } };
    }

    returnToReader(id) {
      const job = this._find(id);
      if (job?.status !== "returning" || job.sentAt) return false;
      return this._change(id, "queued", "", { requireCurrent: true });
    }

    enqueue(input, { reanalyze = false } = {}) {
      const paper = identity(input);
      if (typeof reanalyze !== "boolean" || (reanalyze && paper.origin !== "manual")) {
        throw Error("重新精读需要手动确认。");
      }
      const download = this.state.jobs.find(job => !job.sha256 && sameFile(job, paper)) ||
        this.state.guards.find(job => !job.sha256 && sameFile(job, paper));
      if (download && paper.origin !== "manual" && download.status === "cancelled" && !revoked(download))
        return { added: false, job: { ...download } };
      const existing = this.state.jobs.find(job => samePaper(job, paper)) ||
        this.state.guards.find(job => job.sha256 && samePaper(job, paper));
      const cancelledBeforeSend = existing?.status === "cancelled" && !existing.sentAt &&
        (paper.origin === "manual" || revoked(existing));
      if (existing && !cancelledBeforeSend && (!reanalyze || !terminal(existing))) {
        if (download?.id) this._commit({ jobs: this.state.jobs.filter(job => job !== download) });
        return { added: false, job: { ...existing } };
      }
      const id = download?.status === "downloading" ? download.id : this.state.sequence + 1;
      const job = { ...paper, id, reanalyze, status: "queued", reason: "", attempts: 0, nextAt: 0, sentAt: 0 };
      this._commit({ sequence: Math.max(id, this.state.sequence),
        guards: this.state.guards.filter(entry => entry !== existing && entry !== download),
        jobs: [...this.state.jobs.filter(entry => entry !== existing && entry !== download), job] });
      return { added: true, job: { ...job } };
    }

    pause() {
      if (this.state.paused) return false;
      // Invalidate any outstanding preflight even if resume follows immediately.
      this._commit({ paused: true, jobs: this.state.jobs.map(job =>
        job.status === "preparing" ? { ...job, status: "queued" } : job) });
      return true;
    }

    resume() {
      if (!this.state.paused) return false;
      this._commit({ paused: false });
      return true;
    }

    cancel(id) {
      const job = this._find(id);
      if (!job || job.status === "done" || job.status === "cancelled") return false;
      return this._change(id, "cancelled", awaiting(job) ? messages.cancelled : "");
    }

    revokeAutomatic(origin) {
      const revoke = job => job.origin !== "manual" && job.origin !== origin &&
        !job.sentAt && job.status !== "done" && job.status !== "cancelled";
      if (!this.state.jobs.some(revoke)) return;
      this._commit({ jobs: this.state.jobs.map(job => revoke(job)
        ? { ...job, status: "cancelled", reason: messages.modeChanged, nextAt: 0 } : job) });
    }

    prioritize(id) {
      const job = this._find(id);
      if (!job || !queued(job)) return false;
      this._commit({ jobs: [job, ...this.state.jobs.filter(entry => entry !== job)] });
      return true;
    }

    retry(id) {
      const job = this._find(id);
      if (!job) return false;
      if (awaiting(job)) return this._change(id, "waiting", messages.waiting);
      if (job.status === "downloading") return this._change(id, "downloading", messages.downloading);
      if (job.status !== "failed" && job.status !== "retrying") return false;
      return this._change(id, "queued", "", { attempts: 0 });
    }

    complete(receipt) {
      const job = this.state.jobs.find(awaiting);
      if (this.closed || !job || !receipt || !samePaper(job, receipt) || job.provider !== receipt.provider ||
          (receipt.id != null && job.id !== receipt.id) ||
          (receipt.askedAt != null && (!natural(receipt.askedAt) || receipt.askedAt < job.sentAt)) ||
          (job.baseline && receipt.baseline === job.baseline)) return false;
      return this._change(job.id, "done");
    }

    close() { this.closed = true; }

    delay() {
      if (this.closed || this.busy || this.state.paused) return null;
      const sent = this.state.jobs.find(awaiting);
      if (sent) return sent.status === "review" ? null : 4000;
      const ready = this.state.jobs.filter(job => queued(job) || job.status === "downloading");
      return ready.length ? Math.max(100, Math.min(...ready.map(job => job.nextAt)) - this.now()) : null;
    }

    // One external timer drives the queue. An unresolved send always takes
    // precedence over prioritization, retries and newly arrived papers.
    async tick() {
      if (this.closed || this.busy || this.state.paused) return false;
      const now = this.now();
      const job = this.state.jobs.find(awaiting) ||
        this.state.jobs.find(entry => (queued(entry) || entry.status === "downloading") && entry.nextAt <= now);
      if (!job || job.status === "review") return false;
      this.busy = true;
      try {
        if (awaiting(job)) await this._check(job);
        else if (job.status === "downloading") await this._download(job);
        else await this._dispatch(job);
        return true;
      } finally {
        this.busy = false;
      }
    }

    async _download(job) {
      let resolved, reason;
      try { resolved = await this.download({ ...job }); }
      catch (error) { reason = Object.hasOwn(errors, error?.code) ? errors[error.code] : errors["no-pdf"]; }
      if (this.closed || this._find(job.id) !== job || this.state.paused) return;
      if (resolved && sameFile(job, resolved) && resolved.provider === job.provider &&
          resolved.sourceVersion === job.sourceVersion && resolved.origin === job.origin) {
        this.enqueue(resolved);
        return;
      }
      const attempts = job.attempts + 1;
      this._change(job.id, "downloading", reason || messages.downloading,
        { attempts, nextAt: this.now() + retryDelay(attempts) });
    }

    async _check(job) {
      let result;
      try { result = await this.reconcile({ ...job }); }
      catch (_) { result = "waiting"; }
      if (this.closed || this._find(job.id) !== job) return;
      if (result === "done") this._change(job.id, "done");
      else if (result !== "waiting" || this.now() - job.sentAt >= this.reviewAfterMs) {
        this._change(job.id, "review", messages.review);
      }
    }

    async _dispatch(job) {
      const attempts = job.attempts + 1;
      this._change(job.id, "preparing", "", { attempts });
      const preparing = this._find(job.id);
      let marker, active = true;
      // The adapter must call this synchronously immediately before the
      // irreversible submission. A rejected or repeated call must stop it.
      const markSending = (sourceVersion = job.sourceVersion) => {
        if (!natural(sourceVersion) || !sourceVersion) throw Error("论文版本无效。");
        if (!active || this.closed || this.state.paused || this._find(job.id) !== preparing) {
          throw Error("精读任务已暂停、取消或变更，不能发送。");
        }
        this._change(job.id, "waiting", messages.waiting, { sentAt: Math.max(1, this.now()), sourceVersion });
        marker = this._find(job.id);
        return true;
      };
      let result, reason, retryable = false, changed = false;
      try { result = await this.dispatch({ ...preparing }, markSending); }
      catch (error) {
        retryable = error?.retryable === true;
        changed = error?.code === "selection-changed";
        if (Object.hasOwn(errors, error?.code)) reason = errors[error.code];
      }
      finally { active = false; }
      if (this.closed || this._find(job.id) !== (marker || preparing)) return;
      if (result === "done" && (marker || !job.reanalyze)) {
        this._change(job.id, "done");
      } else if (!marker) {
        if (changed) {
          this._change(job.id, "returning", messages.returning, { requireCurrent: true });
        } else if (retryable) {
          this._change(job.id, "retrying", reason || messages.offline, { nextAt: this.now() + retryDelay(attempts) });
        } else this._change(job.id, "failed", reason || messages.failed);
      }
      // Once marked, even a thrown timeout is ambiguous. Never resend it.
    }
  }

  globalThis.PaperFlowReadingQueue = PaperFlowReadingQueue;
  if (typeof module !== "undefined") module.exports = { PaperFlowReadingQueue };
})();
