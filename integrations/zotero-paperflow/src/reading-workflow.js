/* Coordinate Zotero selection, the local Core and GPT Pro. No browser or
 * filesystem privileges are needed by the queue itself. */
"use strict";

(() => {
  const provider = "chatgpt-web";
  const automatic = { open: "first-open", collect: "favorite" };
  const fail = (code, message, retryable = false) => Object.assign(Error(message), { code, retryable });
  const changed = () => fail("selection-changed", "当前论文已切换，请回到目标 PDF。");
  const wrongPdf = () => fail("pdf-changed", "论文或 PDF 版本已变更，请核对附件。");
  const wrongMapping = () => fail("mapping", "请核对个人文库的论文标识和映射。");
  const eligible = (item, library) => item?.libraryID === library && !item.deleted && item.isRegularItem?.();
  const complete = state => state.reading_status?.analysis_status === "complete";
  const digest = state => state.paper?.web_result_sha256 || "";
  const awaiting = job => job.status === "waiting" || job.status === "review";
  const progress = {
    downloading: "等待 PDF 下载", returning: "等待切回 PDF", preparing: "核对 PDF 与论文版本",
    waiting: "等待 GPT Pro 回复", review: "等待核对回执", retrying: "等待再次连接",
  };

  function checkPrompt(prompt, job) {
    // The rendered prompt is the actual payload. Check it independently
    // of the Core response headers before inserting anything in the Reader.
    const block = /^Fixed envelope fields:\n(\{[\s\S]*?\})\n\nPaper metadata:/m.exec(prompt);
    let identity;
    try { identity = block && JSON.parse(block[1]); } catch (_) {}
    if (!/^# ReadPaper web exchange instructions v7\b/.test(prompt) ||
        identity?.protocol !== "paperflow.web-analysis.v1" || identity.producer !== "gpt-pro")
      throw fail("unsupported", "请更新 PaperFlow Core。");
    if (identity.paper_uid !== job.uid || identity.pdf_sha256 !== job.sha256 ||
        identity.source_version !== job.sourceVersion || identity.provider !== job.provider) throw wrongPdf();
  }

  class PaperFlowReadingWorkflow {
    constructor(options) {
      Object.assign(this, options);
      this.timers = new Map();
      this.triggerEpoch = 0;
      this.queue = new options.Queue({
        read: () => this.read("queue"),
        write: json => this.write("queue", json),
        dispatch: (job, mark) => this.dispatch(job, mark),
        download: job => this.download(job),
        reconcile: job => this.reconcile(job),
        onChange: () => { this.wake(); this.refresh(); },
      });
      this.wake();
    }

    mode() {
      const value = this.read("mode");
      return Object.values(automatic).includes(value) ? value : "off";
    }

    canSend() {
      return Boolean(this.valid() && this.ready() && this.router?.enabled() && this.router.browserMode() && !this.router.closed);
    }

    snapshot() {
      const state = this.queue.snapshot();
      for (const job of state.jobs) {
        job.progress = progress[job.status] || "";
        job.step = job.status === "done" ? 4 : job.sentAt ? 3 : 1;
        if (job.status === "preparing" && this.preparing?.id === job.id) {
          job.progress = this.preparing.label;
          job.step = this.preparing.step;
        }
        if (awaiting(job) && this.archiving?.id === job.id) {
          job.progress = "正在归档回复并复核原文";
          job.step = 4;
        }
      }
      return { ...state, mode: this.mode(), provider, canSend: this.canSend() };
    }

    stageLabel(job, label, step = 2) {
      this.preparing = { id: job.id, label, step };
      Promise.resolve().then(() => !this.closed && this.refresh()).catch(() => {});
    }

    beginArchive(uid) {
      const job = this.queue.snapshot().jobs.find(awaiting);
      if (!job || job.uid !== uid || this.closed || !this.valid()) return;
      const token = this.archiving = { id: job.id };
      Promise.resolve().then(() => !this.closed && this.refresh()).catch(() => {});
      return () => {
        if (this.archiving !== token) return;
        this.archiving = null;
        Promise.resolve().then(() => !this.closed && this.refresh()).catch(() => {});
      };
    }

    setMode(request) {
      const { mode } = request;
      if (mode !== "off" && (!Object.values(automatic).includes(mode) || request.confirmed !== true ||
          request.provider !== provider || !this.canSend())) throw fail("disabled", "请确认自动精读的范围和 ChatGPT 连接。");
      this.write("mode", mode);
      if (this.mode() !== mode) throw Error("无法保存自动精读设置。");
      this.clearTriggers();
      this.queue.revokeAutomatic(Object.keys(automatic).find(origin => automatic[origin] === mode));
      return mode === "off" ? "已关闭自动精读，已发送的任务仍会核对回执。" : "已保存触发方式，仅处理后续事件。";
    }

    manage({ action, id }) {
      if (!["pause", "resume", "retry", "prioritize", "cancel"].includes(action) || !this.queue[action](id))
        throw Error("任务状态已改变，请核对队列。");
      return "已更新精读队列。";
    }

    close() {
      this.closed = true;
      this.queue.close();
      this.win.clearTimeout(this.timer);
      this.clearTriggers();
    }

    clearTriggers() {
      this.triggerEpoch++;
      for (const timer of this.timers.values()) this.win.clearTimeout(timer);
      this.timers.clear();
    }

    wake() {
      if (this.closed || this.queue.busy) return;
      const delay = this.queue.delay();
      if (delay == null) return;
      const next = Date.now() + delay;
      if (this.timer != null && this.nextRun <= next) return;
      if (this.timer != null) this.win.clearTimeout(this.timer);
      this.nextRun = next;
      this.timer = this.win.setTimeout(async () => {
        this.timer = null;
        if (this.closed || !this.valid()) return;
        try { await this.queue.tick(); }
        catch (error) { this.report(error); return; }
        this.wake();
      }, delay);
    }

    async selection(target) {
      const ctx = await this.api.currentReplyContext();
      const { item } = ctx;
      if (!this.valid() || ctx.win !== this.win || !eligible(item, this.libraryID) ||
          target.itemKey !== item.key || target.itemID !== item.id || target.libraryID !== item.libraryID)
        throw changed();
      if ("attachmentID" in target && target.attachmentID !== (ctx.attachment?.id ?? null)) throw changed();
      if (target.uid && target.uid !== this.api.paperUid(item)) throw wrongMapping();
      return ctx;
    }

    async singlePdf(item, preferred) {
      if (preferred) {
        if (preferred.isPDFAttachment?.() && !preferred.deleted && preferred.parentItem?.id === item.id) return preferred;
        throw wrongPdf();
      }
      const attachments = await Promise.all(item.getAttachments().map(id => this.api.getItemById(id)));
      const pdfs = attachments.filter(file => file?.isPDFAttachment?.() && !file.deleted && file.parentItem?.id === item.id);
      if (pdfs.length > 1) throw fail("no-pdf", "这篇论文有多个 PDF，请先打开要精读的那一份。");
      if (!pdfs.length) throw fail("no-pdf", "请先添加论文的 PDF。");
      return pdfs[0];
    }

    current(id) {
      return this.valid() && !this.closed && this.getWindow() === this.win &&
        this.reader(this.win.Zotero_Tabs.selectedID)?.itemID === id;
    }

    notify(event, type, ids) {
      if (this.closed || (this.opening && type === "tab") || !ids?.length) return;
      const mode = this.mode();
      if (type === "tab" && ["add", "select"].includes(event) &&
          (mode === "first-open" || this.queue.snapshot().jobs.some(job => job.status === "returning"))) {
        for (const tab of ids) this.schedule("open", tab);
      }
      if (mode === "favorite" && type === "item" && event === "add") {
        for (const id of ids) if (!this.archiveWrite(id)) this.schedule("collect", id);
      }
      if (mode === "favorite" && type === "item" && event === "modify") {
        const pending = this.queue.snapshot().jobs.filter(job => job.status === "downloading");
        if (pending.length) for (const id of ids) this.modified(id, pending).catch(this.report);
      }
    }

    async modified(id, pending) {
      const attachment = await this.api.getItemById(id);
      if (this.closed || !this.valid() || this.mode() !== "favorite" || this.archiveWrite(id) ||
          !attachment?.isPDFAttachment?.() || attachment.deleted) return;
      const job = pending.find(entry => entry.attachmentKey === attachment.key &&
        entry.libraryID === attachment.libraryID && entry.itemKey === attachment.parentItem?.key);
      if (job && this.queue.snapshot().jobs.some(entry => entry.id === job.id && entry.status === "downloading"))
        this.queue.retry(job.id);
    }

    schedule(origin, id, attempt = 0) {
      const epoch = this.triggerEpoch;
      const key = origin + "/" + id;
      this.win.clearTimeout(this.timers.get(key));
      this.timers.set(key, this.win.setTimeout(async () => {
        this.timers.delete(key);
        if (this.closed || !this.valid() || epoch !== this.triggerEpoch ||
            origin !== "open" && this.mode() !== automatic[origin]) return;
        try {
          const open = origin === "open";
          if (open && this.win.Zotero_Tabs.selectedID !== id) return;
          const itemID = open ? this.reader(id)?.itemID : id;
          if (!itemID) return;
          const item = await this.api.getItemById(itemID);
          const attachment = item?.isPDFAttachment?.() && !item.deleted ? item : null;
          if (open && !attachment) return;
          const parent = attachment ? attachment.parentItem : item;
          if (!eligible(parent, this.libraryID) || this.archiveWrite(itemID) || epoch !== this.triggerEpoch) return;
          if (open) {
            const waiting = this.queue.snapshot().jobs.find(job => job.status === "returning" &&
              job.libraryID === parent.libraryID && job.itemKey === parent.key && job.attachmentKey === attachment.key);
            if (waiting) {
              if (this.allowed(waiting) && this.current(attachment.id)) this.queue.returnToReader(waiting.id);
              return;
            }
            if (this.mode() !== "first-open") return;
          }
          const file = await this.singlePdf(parent);
          if (attachment && file.id !== attachment.id) return;
          await this.capture(parent, file, origin, {}, epoch);
        } catch (error) {
          if (epoch !== this.triggerEpoch) return;
          if (error.code === "no-pdf" && attempt < 3 && !this.closed && this.mode() === automatic[origin])
            this.schedule(origin, id, attempt + 1);
          else this.report(error);
        }
      }, 1500 * (2 ** attempt)));
    }

    async start(target) {
      if (target.confirmed !== true || target.provider !== provider || !this.canSend())
        throw fail("disabled", "请先确认本篇论文使用 ChatGPT 论文模式。");
      const { item, attachment } = await this.selection(target);
      const file = await this.singlePdf(item, attachment);
      const { added, job } = await this.capture(item, file, "manual", target);
      if (!added) return job.status === "done" ? "已有这份 PDF 的结果，请查看精读或选择重新分析。" :
        "这份 PDF 已有任务，请在队列中查看或重试。";
      return this.queue.snapshot().paused ? "已加入精读队列，当前已暂停。" : "已加入精读队列，可在队列中查看进度。";
    }

    async capture(item, file, origin, target = {}, epoch = this.triggerEpoch) {
      const { paper_uid: uid, paper_arxiv_version: sourceVersion } = await this.api.paperSnapshot(item);
      const identity = { uid, itemKey: item.key, attachmentKey: file.key, libraryID: item.libraryID,
        sourceVersion, provider, origin, requireCurrent: origin === "open" || origin === "manual" && this.current(file.id) };
      const pdf = await this.localPdf(item, file);
      if (origin !== "manual" && epoch !== this.triggerEpoch) return;
      if (!pdf) {
        if (origin === "collect" && !this.closed && this.valid() && this.mode() === "favorite" &&
            this.api.paperUid(item) === uid) return this.queue.waitForDownload(identity);
        throw fail("no-pdf", "请先下载当前论文的 PDF。");
      }
      if (pdf.key !== file.key || pdf.id !== file.id) throw wrongPdf();
      identity.sha256 = pdf.sha256;
      if (target.reanalyze) {
        const state = await this.workspace(identity, !this.api.explicitPaperVersion(item));
        identity.sourceVersion = state.paper.paper_arxiv_version;
        identity.baseline = digest(state);
      }
      if (origin === "manual") {
        const ctx = await this.selection(target);
        if (ctx.attachment && ctx.attachment.id !== file.id) throw changed();
      } else if (this.mode() !== automatic[origin] || origin === "open" && !this.current(file.id)) throw changed();
      if (!this.valid() || this.closed || this.api.paperUid(item) !== uid) throw wrongMapping();
      return this.queue.enqueue(identity, { reanalyze: target.reanalyze === true });
    }

    async localPdf(item, file) {
      try { return await this.api.pdfAttachment(item, file.id); }
      catch (error) {
        // Zotero may expose a path before the storage provider creates it.
        if (["NotFoundError", "NS_ERROR_FILE_NOT_FOUND"].includes(error.name) || error.code === "ENOENT") return null;
        throw error;
      }
    }

    async download(job) {
      if (job.origin !== "collect" || this.mode() !== "favorite" || !this.valid()) throw wrongMapping();
      const pair = await this.api.readerPaper(job.libraryID, job.attachmentKey, job.itemKey);
      if (!pair || !eligible(pair.parent, this.libraryID) || pair.parent.key !== job.itemKey ||
          this.api.paperUid(pair.parent) !== job.uid || pair.attachment.key !== job.attachmentKey ||
          this.archiveWrite(pair.attachment.id)) throw wrongMapping();
      const { parent, attachment } = pair;
      if ((await this.singlePdf(parent)).id !== attachment.id) throw wrongPdf();
      const version = this.api.explicitPaperVersion(parent);
      if (version && version !== job.sourceVersion) throw wrongPdf();
      const pdf = await this.localPdf(parent, attachment);
      if (!pdf) return null;
      if (this.closed || !this.valid() || this.mode() !== "favorite" ||
          pdf.id !== attachment.id || pdf.key !== job.attachmentKey) throw wrongMapping();
      return { ...job, sha256: pdf.sha256 };
    }

    async workspace(job, unversioned = false) {
      const state = await this.client.itemWorkspace(job.itemKey);
      const ref = state?.mapping?.zotero;
      if (!this.valid() || !state?.ok || !state.linked || state.item_key !== job.itemKey ||
          state.paper_uid !== job.uid || ref?.item_key !== job.itemKey ||
          (ref.library_id != null && String(ref.library_id) !== String(job.libraryID))) throw wrongMapping();
      if (job.sha256 && (state.paper?.system_content_hash !== job.sha256 ||
          (!unversioned && state.paper.paper_arxiv_version !== job.sourceVersion) || !state.reading_status?.pdf_ready)) throw wrongPdf();
      return state;
    }

    async verify(job, parent, attachment) {
      if (!this.valid() || parent.deleted || attachment.deleted || parent.key !== job.itemKey ||
          this.api.paperUid(parent) !== job.uid || attachment.parentItem?.id !== parent.id) throw wrongMapping();
      if (automatic[job.origin] && (await this.singlePdf(parent)).id !== attachment.id) throw wrongPdf();
      const file = await this.api.pdfAttachment(parent, attachment.id);
      const version = this.api.explicitPaperVersion(parent);
      if (!file || file.key !== job.attachmentKey || file.sha256 !== job.sha256 ||
          (version && job.sourceVersion && version !== job.sourceVersion)) throw wrongPdf();
    }

    async open(attachment, page) {
      if (!page && this.current(attachment.id)) return;
      this.opening = true;
      try {
        const result = await this.openPdf(attachment.id, page ? { pageIndex: page - 1 } : undefined);
        if (result === false || result === null) throw changed();
      }
      finally { this.opening = false; }
      if (!this.current(attachment.id)) throw changed();
    }

    allowed(job) {
      return !this.closed && this.canSend() && job.provider === provider &&
        (job.origin === "manual" || automatic[job.origin] === this.mode());
    }

    async dispatch(job, markSending) {
      if (!this.allowed(job)) throw fail("disabled", "请检查 ChatGPT 论文模式。");
      this.stageLabel(job, progress.preparing, 1);
      const tab = this.win.Zotero_Tabs.selectedID;
      const pair = await this.api.readerPaper(job.libraryID, job.attachmentKey, job.itemKey);
      if (!pair) throw wrongMapping();
      const { parent, attachment } = pair;
      const inReader = () => this.current(attachment.id);
      const selectionValid = () => inReader() ||
        (!job.requireCurrent && job.origin !== "open" && this.win.Zotero_Tabs.selectedID === tab);
      if (!selectionValid()) throw changed();
      await this.verify(job, parent, attachment);
      let prompt;
      try {
        this.stageLabel(job, "正在同步本地 PDF", 1);
        const result = await this.stage(parent, attachment.id);
        const explicit = this.api.explicitPaperVersion(parent);
        if (result.status === "manual-review" || result.snapshot.paper_uid !== job.uid ||
            result.attachmentID !== attachment.id || result.sha256 !== job.sha256 ||
            (explicit && result.sourceVersion !== explicit) || !Number.isSafeInteger(result.sourceVersion) || result.sourceVersion < 1)
          throw wrongPdf();
        // A Zotero URL without a version defaults to v1 in its export.
        // Only the identical file staged in Core may supply the actual version.
        job.sourceVersion = result.sourceVersion;
        const state = await this.workspace(job);
        if (complete(state) && !job.reanalyze) return "done";
        if (job.reanalyze && digest(state) !== job.baseline) throw wrongPdf();
        if (!selectionValid()) throw changed();
        this.stageLabel(job, "正在准备精读提示词");
        prompt = await this.prepare(job);
        checkPrompt(prompt, job);
      } catch (error) {
        if (error.code && !error.coreUnreachable) throw error;
        throw fail("core", "请检查论文库的 Core。", Boolean(error.coreUnreachable ||
          error.receipt?.status === "workspace-busy" || error.httpStatus >= 500));
      }
      const pending = () => this.allowed(job) &&
        this.queue.snapshot().jobs.some(entry => entry.id === job.id && entry.status === "preparing");
      if (!pending() || !selectionValid()) throw changed();
      if (this.router.busy) throw fail("busy", "正在处理上一轮。", true);
      return this.router.withReader(async () => {
        const adapter = new this.Adapter(this.win, this.router);
        const prior = adapter.controls();
        if (prior) adapter.check(prior, "");
        this.stageLabel(job, "正在准备 GPT Pro 全文上下文");
        await this.open(attachment);
        const current = () => pending() && inReader();
        await adapter.send({ attachmentID: attachment.id, job, prompt, current, markSending: () => markSending(job.sourceVersion),
          progress: label => this.stageLabel(job, label),
          verify: () => this.verify(job, parent, attachment) });
      }, { job });
    }

    async reconcile(job) {
      const request = this.router?.pendingReading
        ? this.router.pendingReading(job, await this.vaultKey?.())
        : this.router?.pendingFor(job.uid);
      if (request) {
        if (request.scope !== "library:" + job.libraryID + ":attachment:" + job.attachmentKey ||
            request.since < job.sentAt - 1000) return "review";
        if (this.router.busy || !this.canSend()) return "waiting";
        try { await this.router.withReader(() => this.router.finish(this.win, request)); }
        catch (_) { return "review"; }
      }
      const state = await this.workspace(job);
      if (!complete(state) || state.paper.ai_analysis_publisher !== "gpt-pro" ||
          state.paper.ai_analysis_provider !== job.provider || !digest(state) || digest(state) === job.baseline)
        return "waiting";
      return await this.confirm(job, { baseline: digest(state) }) ? "done" : "waiting";
    }

    async confirm(job, receipt) {
      const vaultKey = this.router ? await this.vaultKey?.() : null;
      if (this.closed || !this.valid() || !this.queue.complete({ ...receipt, id: job.id,
        uid: job.uid, sha256: job.sha256, provider: job.provider })) return false;
      // A verified manual import may complete the job after the original
      // browser tab closed. Do not require that stale tab on the next turn.
      this.router?.releaseReading?.(job, vaultKey);
      // Only the code path that committed the matching receipt may attach
      // Markdown, even when the clipboard, history and timer finish together.
      await this.project(job);
      return true;
    }

    async saved(packet, askedAt) {
      const job = this.queue.snapshot().jobs.find(awaiting);
      if (!job || !Number.isSafeInteger(askedAt) || packet.source_version !== job.sourceVersion ||
          packet.paper_uid !== job.uid || packet.pdf_sha256 !== job.sha256 || packet.provider !== job.provider) return false;
      return this.confirm(job, { askedAt });
    }

    async manualSaved(receipt) {
      const job = this.queue.snapshot().jobs.find(awaiting);
      if (this.closed || !this.valid() || !job || !receipt || this.archiving && this.archiving.id !== job.id ||
          typeof receipt.analysis_reused !== "boolean" || receipt.producer !== "gpt-pro" ||
          receipt.paper_uid !== job.uid || receipt.provider !== job.provider ||
          receipt.pdf_sha256 !== job.sha256 || receipt.source_version !== job.sourceVersion ||
          !/^[0-9a-f]{64}$/.test(receipt.web_result_sha256) || receipt.web_result_sha256 === job.baseline) return false;
      // The local import is independent of any unfinished routing operation.
      // Confirm its exact result in the bound Vault before releasing the queue.
      const state = await this.workspace(job);
      if (!complete(state) || state.paper.ai_analysis_publisher !== "gpt-pro" ||
          state.paper.ai_analysis_provider !== job.provider || digest(state) !== receipt.web_result_sha256) return false;
      return this.confirm(job, { baseline: receipt.web_result_sha256 });
    }

    async view(target) {
      const { item } = await this.selection(target);
      const state = await this.workspace(target);
      if (!complete(state) && !state.reading_status?.discussion_count) throw Error("本篇还没有可查看的精读。");
      const result = await this.client.aiMarkdown(target.uid, item.key);
      if (!result?.content) throw Error("精读正文暂不可用。");
      await this.selection(target);
      return { message: "已读取本篇精读。", content: result.content, filename: result.filename };
    }

    async navigate(target, review = false) {
      const { item, attachment } = await this.selection(target);
      const pdf = await this.singlePdf(item, attachment);
      const state = await this.workspace(target);
      const report = state.reading_status?.review;
      if (review && !(Number.isInteger(target.page) && target.page > 0 && target.page <= report?.page_count &&
          ([...(report.issues || []), ...(report.supplements || [])].some(issue => issue.page === target.page) ||
            report.coverage?.some(section => section.pages?.includes(target.page)))))
        throw Error("复核页码不可用，请刷新。");
      await this.verify({ ...target, sha256: state.paper.system_content_hash, attachmentKey: pdf.key,
        sourceVersion: state.paper.paper_arxiv_version }, item, pdf);
      const current = await this.selection(target);
      if (current.attachment && current.attachment.id !== pdf.id) throw changed();
      await this.open(pdf, review ? target.page : undefined);
      if (review) return "已打开第 " + target.page + " 页。";
      const adapter = new this.Adapter(this.win, this.router);
      const active = () => this.current(pdf.id);
      await adapter.reveal(active);
      if (!this.canSend() || target.provider !== provider) return "已打开侧栏，请核对网站与对话后追问。";
      const route = await this.router.withReader(() => this.router.route(this.win, pdf.id, active));
      if (route?.paper.uid !== target.uid) throw changed();
      return "已打开本篇 ChatGPT 会话，可以继续提问。";
    }
  }

  globalThis.PaperFlowReadingWorkflow = PaperFlowReadingWorkflow;
  if (typeof module !== "undefined") module.exports = { PaperFlowReadingWorkflow };
})();
