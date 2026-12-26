/* Lightweight Zotero-native PaperFlow control center. */

"use strict";

class PaperFlowControlCenter {
  constructor(zotero, options = {}) {
    this.Zotero = zotero;
    this.clientProvider = options.clientProvider || (() => null);
    this.reader = options.reader || null;
    this.actions = options.actions || {};
    this.notify = options.notify || (() => {});
    this.root = null;
    this.coreBadge = null;
    this.jobStatus = null;
    this.activeTab = "analysis";
  }

  _window() { return this.Zotero?.getMainWindow?.() || null; }

  _html(doc, tag) {
    return typeof doc.createElementNS === "function"
      ? doc.createElementNS("http://www.w3.org/1999/xhtml", tag)
      : doc.createElement(tag);
  }

  _button(doc, label, handler) {
    const button = this._html(doc, "button");
    button.type = "button";
    button.textContent = label;
    let last = 0;
    const invoke = (event) => {
      if (button.disabled || button.hidden || button.matches?.(":disabled")) return;
      const now = Date.now();
      if (now - last < 50) return;
      last = now;
      return handler(event);
    };
    button.addEventListener("command", invoke);
    button.addEventListener("click", invoke);
    return button;
  }

  _card(doc, title, description, buttons = []) {
    const card = this._html(doc, "section");
    card.className = "paperflow-control-card";
    const heading = this._html(doc, "h3");
    heading.textContent = title;
    const text = this._html(doc, "p");
    text.textContent = description;
    card.append(heading, text, ...buttons);
    return card;
  }

  _tab(doc, key, label, activate) {
    const tab = this._button(doc, label, () => activate(key));
    tab.className = "paperflow-control-tab";
    tab.dataset.tab = key;
    if (key === this.activeTab) tab.classList.add("is-active");
    tab.setAttribute("role", "tab");
    tab.setAttribute("aria-selected", key === this.activeTab ? "true" : "false");
    return tab;
  }

  _panel(doc, key) {
    const panel = this._html(doc, "section");
    panel.className = "paperflow-control-panel";
    panel.dataset.tabPanel = key;
    panel.setAttribute("role", "tabpanel");
    panel.hidden = key !== this.activeTab;
    return panel;
  }

  _activateTab(key) {
    if (key !== this.activeTab) this._cancelConfirmation();
    if (key !== "board") this._board?.clear();
    this.activeTab = key;
    if (!this.root) return;
    for (const tab of this.root.querySelectorAll?.("[data-tab]") || []) {
      const selected = tab.dataset.tab === key;
      tab.setAttribute("aria-selected", selected ? "true" : "false");
      tab.classList.toggle("is-active", selected);
    }
    for (const panel of this.root.querySelectorAll?.("[data-tab-panel]") || []) {
      panel.hidden = panel.dataset.tabPanel !== key;
    }
    if (key === "queue") this.refreshQueue();
    if (key === "board") this._board?.refresh();
  }

  async showAnalysis({ prepare = false, start = false } = {}) {
    this._activateTab("analysis");
    if (prepare) return this._prepare?.(true);
    if (start && this.root && !this._working?.()) {
      const root = this.root;
      await this.refresh();
      if (this.root !== root || root?.hidden || this.activeTab !== "analysis" || this._working()) return;
      if (this._provider) this._provider.value = this.actions.gptProvider?.() || "chatgpt-web";
      if (!this._primary.upgrade.hidden) return this._askVersionChange();
      if (this._complete() && this.actions.viewReading) return this._runReading("viewReading", this._target());
      if (this._currentJob()) return this._activateTab("queue");
      this._askReading(false);
    }
  }

  _cancelConfirmation() {
    if (!this._confirmation) return;
    this._confirmation.hidden = true;
    this._confirmation.textContent = "";
    this._confirmation = null;
  }

  _confirm(doc, area, message, label, action) {
    this._cancelConfirmation();
    this._confirmation = area;
    area.hidden = false;
    const description = this._html(doc, "div");
    description.textContent = message;
    const accept = this._button(doc, label, () => {
      if (this._confirmation !== area || area.hidden || !this.root || this.root.hidden) return;
      this._cancelConfirmation();
      return action();
    });
    area.append(description, accept, this._button(doc, "返回", () => this._cancelConfirmation()));
  }

  _complete() {
    const state = this.reader?.state;
    return (state?.reading_status?.analysis_status || state?.analysis?.status ||
      state?.paper?.ai_analysis_status) === "complete";
  }

  _target() {
    const win = this._window();
    const tab = win?.Zotero_Tabs?.selectedID;
    const pdf = tab && tab !== "zotero-pane" ? this.Zotero.Reader?.getByTabID?.(tab)?.itemID :
      win?.ZoteroPane?.getSelectedItems?.()?.find(item => item.isPDFAttachment?.())?.id;
    return {
      itemKey: this.reader?.itemKey || "", uid: this.reader?.readingSummary?.()?.uid || "",
      itemID: this._item?.id, libraryID: this._item?.libraryID,
      provider: this._provider?.value, attachmentID: pdf ?? null,
    };
  }

  async _matches(target) {
    const item = await this.reader?.selectedItem?.();
    return Boolean(item && target.itemKey && target.itemKey === String(item.key || item.id) &&
      target.itemID === item.id && target.libraryID === item.libraryID &&
      target.attachmentID === this._target().attachmentID &&
      target.uid === this._target().uid && target.provider === this._provider?.value);
  }

  async _runReading(name, target, apply = null) {
    const root = this.root;
    if (!root || root.hidden || this._working?.()) return;
    if (this._hasManualRetry?.()) {
      this.replyStatus.textContent = "还有一份待确认的回复，请先完成保存或取消。";
      return;
    }
    this._cancelConfirmation();
    const status = this.replyStatus;
    this._readingActions.disabled = true;
    try {
      const matches = async () => name === "inspectReading" && !target.itemKey
        ? !this.reader?.itemKey : this._matches(target);
      if (!await matches()) throw Error("条目或服务已切换，请核对后重试。");
      if (root !== this.root || root.hidden) return;
      status.textContent = "正在核对当前论文…";
      const result = apply ? await apply() : await this.actions[name](target);
      if (!await matches() || root !== this.root || root.hidden) {
        status.textContent = "";
        return;
      }
      if (name === "inspectReading" || name === "openReadingSidebar") {
        this._renderChecks(result.items);
      } else if (name === "planReadingAction") {
        if (this.activeTab !== "analysis") return;
        status.textContent = "";
        const area = this._primary.confirmation;
        const title = this._item?.getField?.("title") || target.uid;
        this._confirm(this._window().document, area, "《" + title + "》 " + result.message, result.confirm,
          () => this._runReading("applyReadingAction", target, result.apply));
        area.scrollIntoView?.({ block: "nearest" });
        return;
      } else if (name === "applyReadingAction") {
        this._progress.checks.hidden = true;
        await this.refresh();
      } else if (name === "viewReading") {
        if (!result?.content) throw Error("暂无可查看的精读正文。");
        const content = String(result.content);
        const header = /^\uFEFF?---\r?\n([\s\S]*?)\r?\n---\r?\n/.exec(content);
        const properties = header && /^type: paper-ai-analysis\s*$/m.test(header[1]) ? header[1] : "";
        this._preview.title.textContent = result.filename || "精读正文";
        this._preview.body.textContent = properties ? content.slice(header[0].length).trimStart() : content;
        this._preview.body.scrollTop = 0;
        this._preview.properties.textContent = properties;
        this._preview.source.hidden = !properties;
        this._preview.source.open = false;
        this._preview.box.hidden = false;
        this._preview.box.open = true;
      }
      status.textContent = typeof result === "string" ? result : result?.message || "";
      if (name === "startReading") await this.refresh();
    } catch (error) {
      if (root === this.root && !root.hidden && this.reader?.itemKey === target.itemKey) {
        status.textContent = String(error.message || error) +
          (name === "startReading" ? " 可先核对队列，未发送时可改用手动复制。" : "");
      }
    } finally {
      if (this.root === root) this._readingActions.disabled = false;
    }
  }

  _askReading(reanalyze = false) {
    if (!this._primary || this._working?.() || this.root?.hidden) return;
    if (this._hasManualRetry?.()) {
      this.replyStatus.textContent = "还有一份待确认的回复，请先完成保存或取消。";
      return;
    }
    const target = this._target();
    if (!target.itemKey) {
      this.replyStatus.textContent = "请先单选论文或打开 PDF。";
      return;
    }
    this.replyStatus.textContent = "";
    const site = this._providerName(target.provider);
    const automatic = target.provider === "chatgpt-web" && this._queueState?.canSend === true &&
      typeof this.actions.startReading === "function";
    const stopped = automatic && [...(this._queueState.jobs || []), ...(this._queueState.guards || [])]
      .some(job => job.status === "cancelled" &&
      job.sentAt && job.itemKey === target.itemKey && job.libraryID === target.libraryID);
    if (stopped) reanalyze = true;
    const scope = this._item?.getField?.("title") || target.uid || target.itemKey;
    const message = automatic
      ? (stopped ? "上次已停止跟踪，可能已经发送。请先核对网页，确认需要再发送一次。 " : "") +
        `将通过 GPT Pro 网页连接，把《${scope}》的 PDF 全文文本、论文元数据和精读提示词发送到 ${site} 的论文会话。此次授权仅限本篇，不开启公开发布。`
      : `《${scope}》使用 ${site}。此操作只复制提示词。请核对 GPT Pro 对应的网站，选择「PDF 全文」或手动附上 PDF 后发送。自动发送仅支持 macOS 的 ChatGPT 论文模式。`;
    this._confirm(this._window().document, this._primary.confirmation, message,
      automatic ? (reanalyze ? "确认重新分析" : "确认发送到 ChatGPT") : "复制精读提示词",
      async () => {
        if (automatic) return this._runReading("startReading", { ...target, reanalyze, confirmed: true });
        if (!await this._matches(target)) {
          this.replyStatus.textContent = "条目或服务已切换，请核对后重试。";
          return;
        }
        if (!this.root?.hidden) return this._prepare?.(false);
      });
  }

  async _askVersionChange() {
    if (this._working() || this.root?.hidden) return;
    if (this._hasManualRetry()) {
      this.replyStatus.textContent = "请先处理待确认的回复。";
      return;
    }
    this._cancelConfirmation();
    const root = this.root, target = this._target();
    const progress = this.replyStatus;
    const valid = async () => await this._matches(target) && root === this.root &&
      !root.hidden && this.activeTab === "analysis";
    const change = async action => {
      if (this._working()) return;
      this._readingActions.disabled = true;
      try {
        if (!await valid()) throw Error("请回到要更新的论文。");
        await action();
      } catch (error) {
        if (root === this.root) progress.textContent = String(error.message || error);
      } finally {
        if (root === this.root) this._readingActions.disabled = false;
      }
    };
    await change(async () => {
      progress.textContent = "正在核对新旧 PDF…";
      const proposal = await this.actions.prepareVersionChange(target);
      progress.textContent = "";
      if (!await valid()) return;
      const scope = this._item?.getField?.("title") || target.uid;
      const message = "将《" + scope + "》从 v" + proposal.previous + " 更新到 v" + proposal.version +
        "（新 PDF 的 SHA-256 前缀 " + proposal.hash + "）。保留旧版 PDF、分析和个人笔记。此操作仅在本机执行。";
      this._confirm(this._window().document, this._primary.confirmation, message, "确认切换版本", () =>
        change(async () => {
          progress.textContent = "正在保存旧版并核对新版…";
          const result = await proposal.apply();
          if (!await valid()) return;
          this._clearPreview();
          progress.textContent = result;
          await this.refresh();
        }));
    });
  }

  _renderChecks(items) {
    const area = this._progress.checks, doc = this._window().document;
    area.textContent = "";
    const info = this._html(doc, "small");
    info.textContent = "本次连接检查 · 可随时重新检查，不会发送论文";
    area.appendChild(info);
    for (const { label, ok, detail } of items) {
      const line = this._html(doc, "div");
      line.className = ok ? "is-ready" : "is-waiting";
      const name = this._html(doc, "strong"), text = this._html(doc, "span");
      name.textContent = (ok ? "✓ " : "· ") + label;
      text.textContent = detail;
      line.append(name, text);
      area.appendChild(line);
    }
    area.hidden = false;
    area.scrollIntoView?.({ block: "nearest" });
  }

  _planButton(doc, label, target) {
    const paper = this.reader.state?.paper;
    const pinned = { ...target, sha256: paper?.system_content_hash, sourceVersion: paper?.paper_arxiv_version };
    return this._button(doc, label, () => this._runReading("planReadingAction", pinned));
  }

  _renderComparison(comparison) {
    const area = this._progress.comparison;
    area.textContent = "";
    area.hidden = !comparison;
    if (!comparison) return;
    const doc = this._window().document;
    const details = this._html(doc, "details");
    const summary = this._html(doc, "summary");
    summary.textContent = "版本变化 · v" + comparison.previous_version + " → v" + comparison.source_version;
    details.appendChild(summary);
    const target = this._target();
    if (this.actions.planReadingAction && target.provider === "chatgpt-web") {
      const sha256 = comparison.pdf_sha256;
      for (const [kind, label] of [["independent", "本版独立会话"], ["previous", "沿用上一版会话"],
        ["comparison", "单独对比两版…"], ["reset-comparison", "断开对比会话…"]]) details.appendChild(this._planButton(doc, label, { ...target, sha256, kind }));
    }
    if (comparison.previous_note_path && this.actions.openObsidian)
      details.appendChild(this._button(doc, "在 Obsidian 查看上一版", () =>
        this._runReading("openObsidian", { ...target, previous: true })));
    for (const change of comparison.changes || []) {
      const block = this._html(doc, "div");
      block.className = "paperflow-evidence";
      const heading = this._html(doc, "strong");
      const status = { changed: "有变化", same: "摘录相同" }[change.status] || "待核对";
      heading.textContent = [change.label, status, change.source === "analysis" ? "精读对照" : "原文摘录"].join(" · ");
      block.appendChild(heading);
      for (const [key, version] of [["before", comparison.previous_version], ["after", comparison.source_version]]) {
        const text = this._html(doc, "div"), page = change[key + "_page"];
        const position = Number.isInteger(page) && page > 0 ? " · 第 " + page + " 页" : "";
        text.textContent = "v" + version + position + "　" + (change[key] || "缺少可对照的内容");
        block.appendChild(text);
      }
      details.appendChild(block);
    }
    area.appendChild(details);
  }

  _providerName(provider) {
    return { "chatgpt-web": "ChatGPT", "gemini-web": "Gemini", "deepseek-web": "DeepSeek" }[provider] || "当前网页服务";
  }

  _queueCard(doc) {
    const fields = this._queue = { doc };
    const mode = fields.mode = this._html(doc, "select");
    mode.setAttribute("aria-label", "自动精读触发方式");
    for (const [value, label] of [["off", "关闭"], ["first-open", "首次打开 PDF"], ["favorite", "收藏到个人文库"]]) {
      const option = this._html(doc, "option");
      option.value = value;
      option.textContent = label;
      mode.appendChild(option);
    }
    mode.value = "off";
    mode.addEventListener("change", () => this._cancelConfirmation());
    const confirmation = fields.confirmation = this._html(doc, "div");
    confirmation.className = "paperflow-confirm";
    confirmation.hidden = true;
    const status = fields.status = this._html(doc, "div");
    status.className = "paperflow-receipt";
    status.setAttribute("aria-live", "polite");
    const apply = fields.apply = this._button(doc, "应用设置", () => {
      const choice = mode.value;
      this._cancelConfirmation();
      const save = () => this._queueAction("setReadingMode", {
        mode: choice, provider: "chatgpt-web", confirmed: true,
      });
      if (choice === "off") return save();
      if (this._queueState?.canSend !== true) {
        status.textContent = "请在 macOS 上开启 ChatGPT 论文模式并连接 GPT Connector 浏览器扩展，或在分析页使用手动复制。";
        return;
      }
      const scope = choice === "first-open"
        ? "首次打开 PDF 的论文"
        : "新收藏的论文或新添加 PDF 的论文";
      this._confirm(doc, confirmation,
        `仅处理启用后个人文库中${scope}，须有唯一可用的当前 PDF。不会扫描旧库。将自动打开阅读标签，通过 GPT Pro 网页连接向 ChatGPT 发送 PDF 全文文本、论文元数据和精读提示词。请先开启 macOS 的 ChatGPT 论文模式。不会开启公开发布，可随时暂停队列。`,
        "确认开启自动精读", save);
    });
    const pause = fields.pause = this._button(doc, "暂停队列", () =>
      this._queueAction("manageReadingQueue", { action: this._queueState?.paused ? "resume" : "pause" }));
    apply.disabled = pause.disabled = true;
    const summary = fields.summary = this._html(doc, "div");
    summary.className = "paperflow-progress-hint";
    const jobs = fields.jobs = this._html(doc, "div");
    return [
      this._card(doc, "自动精读", "默认关闭。仅支持 macOS 的 ChatGPT 论文模式与 GPT Connector 浏览器扩展。关闭后不再自动加入新任务。", [
        mode, apply, confirmation, status,
      ]),
      this._card(doc, "精读队列", "暂停会阻止后续发送。停止跟踪无法撤回已经发送的全文。", [
        summary, pause, this._button(doc, "刷新队列", () => this.refreshQueue()), jobs,
      ]),
    ];
  }

  async _queueAction(name, payload) {
    if (this._queueBusy || !this._queue || this.root?.hidden) return;
    const fields = this._queue;
    this._cancelConfirmation();
    this._queueBusy = true;
    fields.status.textContent = "正在更新队列…";
    try {
      const result = await this.actions[name](payload);
      fields.status.textContent = typeof result === "string" ? result : result?.message || "已更新。";
      if (fields === this._queue) await this.refreshQueue();
    } catch (error) {
      fields.status.textContent = String(error.message || error);
    } finally {
      this._queueBusy = false;
    }
  }

  async refreshQueue() {
    const fields = this._queue;
    if (!fields || !this.actions.readingQueue || this.root?.hidden) return;
    const token = this._queueToken = Symbol();
    try {
      const state = await this.actions.readingQueue();
      if (this._queueToken !== token || fields !== this._queue) return;
      const previous = this._queueState;
      if (previous?.canSend === true && state.canSend !== true) this._cancelConfirmation();
      this._queueState = state;
      if (previous?.mode !== state.mode) fields.mode.value = state.mode || "off";
      fields.apply.disabled = !this.actions.setReadingMode;
      fields.pause.disabled = !this.actions.manageReadingQueue;
      fields.pause.textContent = state.paused ? "恢复队列" : "暂停队列";
      const mode = { "first-open": "首次打开 PDF", favorite: "收藏到个人文库" }[state.mode] || "关闭";
      const jobs = state.jobs || [];
      const active = jobs.filter(job => !["done", "cancelled"].includes(job.status));
      fields.summary.textContent = `自动精读 · ${mode}　${state.paused ? "已暂停" : "未暂停"}　${active.length} 项未完成`;
      this._showQueueProgress();
      if (JSON.stringify(previous?.jobs) === JSON.stringify(jobs)) return;
      this._renderQueueJobs(fields, jobs);
    } catch (error) {
      if (this._queueToken !== token) return;
      this._queueState = null;
      this._cancelConfirmation();
      fields.mode.value = "off";
      fields.apply.disabled = !this.actions.setReadingMode;
      fields.pause.disabled = true;
      fields.jobs.textContent = "";
      fields.summary.textContent = `读取队列失败 · ${error.message || error}`;
    }
  }

  _currentJob() {
    const digest = this.reader?.state?.paper?.system_content_hash;
    return this._queueState?.jobs?.find(job => job.itemKey === this._item?.key &&
      job.libraryID === this._item?.libraryID && (!digest || !job.sha256 || digest === job.sha256) &&
      !["done", "cancelled"].includes(job.status));
  }

  _jobLabel(job) {
    const labels = {
      downloading: "等待 PDF 下载", returning: "等待切回论文", queued: "排队中", preparing: "准备中", retrying: "等待重试", waiting: "等待回复",
      review: "待核对", failed: "失败", done: "已完成", cancelled: "已取消",
    };
    return labels[job.status] || job.status;
  }

  _stepper(doc, job) {
    const list = this._html(doc, "ol");
    list.className = "paperflow-steps";
    list.setAttribute("aria-label", "精读进度");
    const step = job.step || ({ queued: 0, downloading: 1, preparing: 2, waiting: 3, review: 3 }[job.status] ?? 1);
    for (const [i, label] of ["核对 PDF", "准备全文", "等待回复", "归档复核"].entries()) {
      const node = this._html(doc, "li");
      node.textContent = label;
      if (i + 1 < step) node.className = "passed";
      if (i + 1 === step) node.setAttribute("aria-current", "step");
      list.appendChild(node);
    }
    return list;
  }

  _showQueueProgress() {
    const fields = this._progress;
    if (!fields || !this._primary || !this.reader) return;
    const job = this._currentJob();
    const uid = this.reader?.readingSummary?.()?.uid;
    const saved = uid ? this.actions.readerDiscussionStatus?.(uid) || "" : "";
    fields.steps.textContent = "";
    fields.steps.hidden = !job;
    if (job) fields.steps.appendChild(this._stepper(this._window().document, job));
    fields.automatic.textContent = job ? [...new Set([this._queueState.paused ? "队列已暂停" : "",
      this._jobLabel(job), job.progress, job.reason, "见「队列」"].filter(Boolean))].join(" · ") : saved;
    this._primary.start.disabled = Boolean(job) || !this.reader.itemKey ||
      this.reader.state?.reading_status?.analysis_status === "running";
    this._primary.reanalyze.disabled = Boolean(job);
  }

  _renderQueueJobs(fields, jobs) {
    const { doc } = fields;
    fields.jobs.textContent = "";
    const history = this._html(doc, "details");
    const heading = this._html(doc, "summary");
    heading.textContent = "已完成和已取消";
    history.appendChild(heading);
    let hasHistory = false;
    for (const job of jobs) {
      const row = this._html(doc, "div");
      row.className = "paperflow-queue-row";
      const title = this._html(doc, "strong");
      let name;
      try {
        const item = this.Zotero.Items?.getByLibraryAndKey?.(job.libraryID, job.itemKey);
        name = item?.getField?.("title");
      } catch (_) {}
      title.textContent = name || job.title || job.uid || job.itemKey;
      const detail = this._html(doc, "div");
      detail.textContent = [...new Set([this._jobLabel(job), this._providerName(job.provider),
        job.progress, job.reason].filter(Boolean))].join(" · ");
      row.append(title, detail);
      if (["done", "cancelled"].includes(job.status)) {
        history.appendChild(row);
        hasHistory = true;
        continue;
      }
      if (job.status !== "queued") row.appendChild(this._stepper(doc, job));
      const sent = ["waiting", "review"].includes(job.status);
      const command = (action, label) => this._button(doc, label, () => {
        const run = () => this._queueAction("manageReadingQueue", { action, id: job.id });
        if (action === "cancel" && sent) {
          this._confirm(doc, fields.confirmation,
            `停止跟踪《${title.textContent}》的回复不会撤回已发内容。队列未暂停时将继续处理下一篇。`,
            "确认停止跟踪", run);
          fields.confirmation.scrollIntoView?.({ block: "nearest" });
          return;
        }
        if (action === "retry" && !sent) {
          this._confirm(doc, fields.confirmation,
            `重试《${title.textContent}》将通过 GPT Pro 把 PDF 全文文本发送到 ${this._providerName(job.provider)}。请先检查是否已有回复。`,
            "确认重试", run);
          fields.confirmation.scrollIntoView?.({ block: "nearest" });
          return;
        }
        return run();
      });
      if (this.actions.manageReadingQueue) {
        if (["queued", "retrying"].includes(job.status)) row.appendChild(command("prioritize", "优先处理"));
        if (job.status === "downloading") row.appendChild(command("retry", "检查下载"));
        if (sent || job.status === "failed" || job.status === "retrying") {
          row.appendChild(command("retry", sent ? "重新核对回复" : job.status === "retrying" ? "立即重试" : "重试"));
        }
        row.appendChild(command("cancel", sent ? "停止跟踪" : "取消任务"));
      }
      fields.jobs.appendChild(row);
    }
    if (hasHistory) fields.jobs.appendChild(history);
  }

  _dismissGuide() {
    this._guide?.remove?.();
    this._guide = null;
    this._window()?.clearTimeout?.(this._guideTimer);
    this._guideTimer = null;
  }

  _hide() {
    if (this.root) this.root.hidden = true;
    this._cancelConfirmation();
    this._board?.clear();
    this._queueToken = null;
    this._clearPreview();
    this._window()?.clearInterval?.(this._watchTimer);
    this._watchTimer = null;
    this._refreshToken = null;
  }

  _watchSelection(win) {
    if (this._watchTimer != null || !win.setInterval || !this.reader) return;
    let ticks = 0;
    this._watchTimer = win.setInterval(async () => {
      const root = this.root;
      if (!root?.isConnected || root.hidden) return this._hide();
      if (this._watchBusy) return;
      this._watchBusy = true;
      try {
        const item = await this.reader.selectedItem();
        if (this.root !== root || root.hidden) return;
        const key = String(item?.key || item?.id || "");
        const info = this.reader.state?.reading_status;
        if (this.activeTab === "queue" && !this._queueBusy) await this.refreshQueue();
        // Poll Core only for a selection change or a job awaiting a receipt.
        if (key !== this.reader.itemKey || item?.id !== this._item?.id ||
            this._target().attachmentID !== this._progress?.attachmentID ||
            item?.libraryID !== this._item?.libraryID || (++ticks % 6 === 0 &&
            (info?.publication_pending || info?.analysis_status === "running" ||
             (key && this.reader.state?.linked === false)))) await this.refresh();
      } finally {
        this._watchBusy = false;
      }
    }, 2000);
  }

  _showGuide(win, message) {
    this._dismissGuide();
    const doc = win.document;
    const bar = this._html(doc, "aside");
    bar.className = "paperflow-reader-guide";
    const text = this._html(doc, "span");
    text.setAttribute("role", "status");
    text.textContent = message;
    const view = this._button(doc, "查看状态", () => { this.open(); this.showAnalysis(); });
    const dismiss = this._button(doc, "×", () => this._dismissGuide());
    dismiss.setAttribute("aria-label", "关闭精读提示");
    bar.append(text, view, dismiss);
    (doc.body || doc.documentElement).appendChild(bar);
    this._guide = bar;
    this._guideTimer = win.setTimeout?.(() => this._dismissGuide(), 30000);
  }

  _renderProgress() {
    const fields = this._progress;
    const info = this.reader?.readingSummary?.();
    if (!fields || !info) return;
    fields.title.textContent = info.title;
    fields.title.title = info.title;
    for (const key of ["pdf", "analysis", "discussion"]) fields[key].textContent = info[key];
    fields.publication.textContent = info.publication;
    fields.publication.classList.toggle?.("is-warning", info.failed);
    if (this._primary) {
      const state = this.reader.state?.reading_status;
      const completed = this._complete();
      const available = Boolean(info.uid && (completed || state?.discussion_count > 0));
      const candidate = this.actions.newPaperVersion?.(this._item, this.reader.state);
      this._primary.upgrade.hidden = !candidate;
      if (candidate) this._primary.upgrade.textContent = "核对新版 v" + candidate.version;
      this._primary.start.hidden = completed || Boolean(candidate);
      this._showQueueProgress();
      this._primary.view.hidden = !available || !this.actions.viewReading;
      this._primary.view.className = completed ? "is-primary" : "";
      this._primary.follow.hidden = !available || !this.actions.continueReading;
      this._primary.reanalyze.hidden = !completed || Boolean(candidate);
      const target = this._target();
      const sha256 = this.reader.state?.paper?.system_content_hash;
      if (fields.itemKey !== this.reader.itemKey || fields.uid !== info.uid ||
          fields.attachmentID !== target.attachmentID || fields.sha256 !== sha256 ||
          fields.libraryID !== this._item?.libraryID) {
        if (this._confirmation === this._primary.confirmation) this._cancelConfirmation();
        fields.checks.hidden = true;
        this._clearPreview();
      }
      fields.attachmentID = target.attachmentID;
      fields.sha256 = sha256;
      fields.uid = info.uid;
      this._primary.reset.hidden = !info.uid || !sha256 || !this.actions.planReadingAction || target.provider !== "chatgpt-web";
      fields.libraryID = this._item?.libraryID;
      this._renderReview(info.uid && state?.review);
      this._renderComparison(info.uid && state?.version_comparison);
    }
    if (fields.itemKey !== this.reader.itemKey && !this._hasManualRetry?.() && !this._working?.()) {
      this.replyStatus.textContent = "";
    }
    fields.itemKey = this.reader.itemKey;
  }

  _clearPreview() {
    if (!this._preview) return;
    this._preview.box.open = this._preview.source.open = false;
    this._preview.box.hidden = true;
    this._preview.body.textContent = "";
    this._preview.properties.textContent = "";
    this._preview.source.hidden = true;
    this._preview.title.textContent = "";
  }

  _renderReview(review) {
    const area = this._progress.review;
    area.textContent = "";
    area.hidden = !review;
    if (!review) return;
    const doc = this._window().document;
    const matched = review.status === "matched";
    area.classList.toggle?.("is-warning", !matched);
    const label = matched ? "已抽查的文字线索相符" : review.status === "needs_review" ? "需要复核" : "尚未核验";
    const pages = review.pages?.length ? ` · 第 ${review.pages.join("、")} 页` : "";
    const heading = this._html(doc, "div");
    heading.textContent = `原文复核 · ${label}${pages}`;
    area.appendChild(heading);
    for (const issue of review.issues || []) {
      const row = this._html(doc, "div");
      row.textContent = issue.message;
      const page = issue.page;
      if (this.actions.openReviewPage && Number.isInteger(page) && page > 0 && page <= review.page_count) {
        const target = { ...this._target(), page };
        row.appendChild(this._button(doc, `打开第 ${page} 页`, () => this._runReading("openReviewPage", target)));
      }
      area.appendChild(row);
    }
    if (review.coverage?.length) {
      const coverage = this._html(doc, "details"), summary = this._html(doc, "summary");
      summary.textContent = "全文引用覆盖 · 共 " + review.page_count + " 页";
      const help = this._html(doc, "div");
      help.textContent = "仅反映回复中能定位的证据。无法据此判断网页收到或模型读完了多少页。";
      coverage.append(summary, help);
      for (const [index, entry] of review.coverage.entries()) {
        const row = this._html(doc, "div"), desc = this._html(doc, "strong");
        row.className = "paperflow-evidence";
        desc.textContent = entry.label + " · " + entry.detail;
        row.appendChild(desc);
        const target = { ...this._target(), kind: "coverage", index, question: entry.question,
          result: this.reader.state?.paper?.web_result_sha256 };
        for (const page of (entry.pages || []).slice(0, 4)) {
          if (this.actions.openReviewPage && Number.isInteger(page) && page > 0 && page <= review.page_count)
            row.appendChild(this._button(doc, "第 " + page + " 页", () =>
              this._runReading("openReviewPage", { ...target, page })));
        }
        if (entry.question) {
          const text = this._html(doc, "div");
          text.textContent = entry.question;
          row.appendChild(text);
          if (this.actions.copySupplement) row.appendChild(this._button(doc, "复制核对问题", () =>
            this._runReading("copySupplement", target)));
          if (this.actions.planReadingAction && target.provider === "chatgpt-web")
            row.appendChild(this._planButton(doc, "补充精读…", target));
        }
        coverage.appendChild(row);
      }
      area.appendChild(coverage);
    }
    if (review.supplements?.length) {
      const details = this._html(doc, "details");
      const summary = this._html(doc, "summary");
      summary.textContent = "图表与公式补充提问 · " + review.supplements.length;
      details.appendChild(summary);
      for (const [index, entry] of review.supplements.entries()) {
        const row = this._html(doc, "div");
        row.className = "paperflow-evidence";
        const heading = this._html(doc, "strong");
        heading.textContent = entry.label;
        const question = this._html(doc, "div");
        question.textContent = entry.question;
        row.append(heading, question);
        const { page } = entry;
        const target = { ...this._target(), kind: "visual", index, page, question: entry.question,
          result: this.reader.state?.paper?.web_result_sha256 };
        if (this.actions.openReviewPage && Number.isInteger(page) && page > 0 && page <= review.page_count)
          row.appendChild(this._button(doc, "对照第 " + page + " 页", () => this._runReading("openReviewPage", target)));
        if (this.actions.copySupplement) row.appendChild(this._button(doc, "复制补充问题", () =>
          this._runReading("copySupplement", target)));
        if (this.actions.planReadingAction && target.provider === "chatgpt-web")
          row.appendChild(this._planButton(doc, "核对图表与公式…", target));
        details.appendChild(row);
      }
      area.appendChild(details);
    }
    if (review.suggestion) {
      const details = this._html(doc, "details");
      const summary = this._html(doc, "summary");
      summary.textContent = "建议追问";
      const suggestion = this._html(doc, "div");
      suggestion.textContent = review.suggestion;
      details.append(summary, suggestion);
      area.appendChild(details);
    }
  }

  open() {
    const win = this._window();
    if (!win || !win.document) return false;
    this._dismissGuide();
    if (this.root && this.root.isConnected) {
      this.root.hidden = false;
      if (this.activeTab === "board") this._board?.refresh();
      this._watchSelection(win);
      this.refresh();
      return true;
    }
    const doc = win.document;
    if (!doc.getElementById("paperflow-control-center-style")) {
      const style = this._html(doc, "style");
      style.id = "paperflow-control-center-style";
      style.textContent = `
        .paperflow-control-center{--pf-accent:#65a6ff;--pf-line:color-mix(in srgb,currentColor 16%,transparent);box-sizing:border-box;display:block;position:fixed;right:20px;top:64px;width:520px;max-width:calc(100vw - 40px);max-height:calc(100vh - 84px);overflow:auto;z-index:2147483647;background:color-mix(in srgb,var(--material-background,Canvas) 96%,#0d1d34);color:var(--material-text-color,CanvasText);border:1px solid var(--pf-line);border-radius:14px;box-shadow:0 22px 70px #000a;font:menu;animation:paperflow-enter .18s ease-out}
        @keyframes paperflow-enter{from{opacity:0;transform:translateY(-8px) scale(.985)}to{opacity:1;transform:none}}
        .paperflow-control-center[hidden]{display:none}
        .paperflow-control-header{display:flex;justify-content:space-between;align-items:flex-start;padding:18px 20px 14px;background:linear-gradient(135deg,color-mix(in srgb,var(--pf-accent) 13%,transparent),transparent 62%);border-bottom:1px solid var(--pf-line)}
        .paperflow-control-heading{display:grid;gap:3px}
        .paperflow-control-kicker{font-size:10px;font-weight:750;letter-spacing:.15em;text-transform:uppercase;color:var(--pf-accent)}
        .paperflow-control-center h2{margin:0;font-family:"Noto Serif SC","Source Han Serif SC",serif;font-size:23px;font-weight:650;letter-spacing:.01em}
        .paperflow-control-meta{display:flex;align-items:center;gap:8px;margin-top:4px;font-size:11px;opacity:.68}
        .paperflow-core-badge{display:inline-flex;align-items:center;gap:5px}
        .paperflow-core-badge::before{content:"";width:6px;height:6px;border-radius:50%;background:#9aa0a6}
        .paperflow-control-center[data-core="online"] .paperflow-core-badge::before{background:#49c47f;box-shadow:0 0 0 3px #49c47f22}
        .paperflow-control-center[data-core="offline"] .paperflow-core-badge::before{background:#e35d6a}
        .paperflow-control-close{appearance:none;width:30px;height:30px;border:1px solid var(--pf-line);border-radius:8px;background:transparent;color:inherit;font-size:18px;line-height:1;cursor:pointer}
        .paperflow-control-close:hover{background:color-mix(in srgb,currentColor 8%,transparent)}
        .paperflow-control-tabs{overflow-x:auto;display:grid;grid-auto-flow:column;grid-auto-columns:1fr;gap:2px;padding:9px 12px 0;border-bottom:1px solid var(--pf-line);margin:0}
        .paperflow-control-tab{appearance:none;border:0;border-bottom:2px solid transparent;background:transparent;color:inherit;padding:9px 4px 10px;white-space:nowrap;cursor:pointer;font:inherit;font-size:11px;opacity:.58}
        .paperflow-control-tab:hover{opacity:.9}
        .paperflow-control-tab.is-active{font-weight:750;opacity:1;border-bottom-color:var(--pf-accent)}
        .paperflow-control-content{padding:14px}
        .paperflow-control-panel{display:grid;gap:10px;min-height:140px}
        .paperflow-reading-actions{display:grid;gap:10px;min-width:0;padding:0;margin:0;border:0}
        .paperflow-control-panel[hidden]{display:none}
        .paperflow-control-card{display:block;padding:15px;border:1px solid var(--pf-line);border-radius:10px;background:color-mix(in srgb,currentColor 3%,transparent)}
        .paperflow-control-card h3{margin:0 0 5px;font-size:14px}
        .paperflow-control-card p{margin:0 0 12px;font-size:11px;line-height:1.5;opacity:.62}
        .paperflow-control-card button{appearance:none;margin:3px 5px 3px 0;padding:7px 10px;border:1px solid var(--pf-line);border-radius:7px;background:transparent;color:inherit;font:inherit;font-size:11px;font-weight:650;cursor:pointer}
        .paperflow-control-card button:first-of-type,.paperflow-control-card button.is-primary{border-color:transparent;background:var(--pf-accent);color:#071426}
        .paperflow-control-card button:hover{filter:brightness(1.08)}
        .paperflow-reader-row{display:flex;justify-content:space-between;gap:12px;padding:6px 0;border-bottom:1px solid var(--pf-line);font-size:11px}
        .paperflow-reader-label{opacity:.7;flex-shrink:0}.paperflow-reader-value{font-weight:650;text-align:right;overflow-wrap:anywhere}
        .paperflow-control-card button:disabled{opacity:.55;cursor:wait}
        .paperflow-control-card button[hidden],.paperflow-control-content button[hidden]{display:none}
        .paperflow-control-content [hidden]{display:none}
        .paperflow-queue-row button:first-of-type{background:transparent;color:inherit;border-color:var(--pf-line)}
        .paperflow-queue-row{border-top:1px solid var(--pf-line);padding:10px 0;font-size:12px;line-height:1.55;overflow-wrap:anywhere}
        .paperflow-steps{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));padding:0;gap:5px;margin:10px 0 6px;list-style:none}
        .paperflow-steps li{border-top:3px solid var(--pf-line);padding-top:5px;font-size:11px;opacity:.65;text-align:center}
        .paperflow-steps li.passed{border-color:#42ad80;opacity:.9}
        .paperflow-steps li[aria-current=step]{border-color:var(--pf-accent);font-weight:700;opacity:1}
        .paperflow-evidence{border-top:1px solid var(--pf-line);line-height:1.65;font-size:12px;padding:9px 0;overflow-wrap:anywhere;user-select:text;color:var(--material-text-color,CanvasText);font-weight:normal}
        .paperflow-evidence div{margin:5px 0}
        .paperflow-checks{margin:8px 0;font-size:12px;line-height:1.6}
        .paperflow-checks div{padding:5px 0;display:grid;grid-template-columns:9em 1fr;gap:8px;border-bottom:1px solid var(--pf-line);overflow-wrap:anywhere}
        .paperflow-checks .is-ready strong{color:light-dark(#106b48,#78dbb0)}
        .paperflow-checks .is-waiting strong{color:light-dark(#884208,#ffba77)}
        .paperflow-confirm{white-space:pre-wrap;margin-top:8px;padding:10px;border-left:3px solid var(--pf-accent);background:color-mix(in srgb,var(--pf-accent) 8%,transparent);font-size:12px;line-height:1.6;overflow-wrap:anywhere}
        .paperflow-preview pre{max-height:38vh;overflow:auto;white-space:pre-wrap;overflow-wrap:anywhere;font:menu;font-size:13px;line-height:1.75;user-select:text}
        .paperflow-control-content summary{cursor:pointer;font-size:12px;font-weight:650;margin:8px 0}
        .paperflow-progress-title{font-size:14px;font-weight:650;line-height:1.45;overflow-wrap:anywhere;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
        .paperflow-progress-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));margin:12px 0;gap:8px}
        .paperflow-progress-grid div{display:grid;gap:5px;padding:8px;border-left:2px solid var(--pf-accent);background:color-mix(in srgb,var(--pf-accent) 6%,transparent)}
        .paperflow-progress-grid small{font-size:11px;opacity:.74}.paperflow-progress-grid strong{font-size:12px}
        .paperflow-progress-hint,.paperflow-receipt{font-size:12px;line-height:1.55;overflow-wrap:anywhere}
        .paperflow-progress-hint.is-warning{font-weight:650;color:light-dark(#a13a13,#ffae80)}
        .paperflow-receipt:not(:empty){padding-top:9px;margin:0}.paperflow-receipt:empty{display:none}
        .paperflow-control-card select{max-width:100%;padding:6px 4px;margin-right:7px;font:inherit;font-size:12px}
        .paperflow-reader-guide{font:menu;font-size:12px;line-height:1.55;position:fixed;left:18px;bottom:20px;display:flex;align-items:center;gap:9px;max-width:min(440px,calc(100vw - 70px));padding:12px 14px;background:var(--material-background,Canvas);color:var(--material-text-color,CanvasText);border:1px solid color-mix(in srgb,currentColor 22%,transparent);border-radius:10px;box-shadow:0 5px 22px #0003;z-index:2147483646}
        .paperflow-reader-guide span{overflow-wrap:anywhere}
        .paperflow-reader-guide button{font:inherit;flex-shrink:0;cursor:pointer;padding:4px 7px}
        .paperflow-reader-title{margin:4px 0 8px;font-family:"Noto Serif SC","Source Han Serif SC",serif;font-size:18px}
        .paperflow-reader-summary{margin:10px 0;padding:9px 11px;border-left:3px solid var(--pf-accent);background:color-mix(in srgb,var(--pf-accent) 7%,transparent)}
        .paperflow-reader-error{color:#e35d6a;padding:8px 0}
      `;
      (doc.head || doc.documentElement).appendChild(style);
    }
    const root = this._html(doc, "aside");
    root.id = "paperflow-control-center";
    root.className = "paperflow-control-center";
    root.setAttribute("role", "dialog");
    root.setAttribute("aria-label", "PaperFlow 控制中心");
    const header = this._html(doc, "header");
    header.className = "paperflow-control-header";
    const heading = this._html(doc, "div");
    heading.className = "paperflow-control-heading";
    const kicker = this._html(doc, "div");
    kicker.className = "paperflow-control-kicker";
    kicker.textContent = "Research Operations";
    const title = this._html(doc, "h2");
    title.textContent = "PaperFlow 控制中心";
    const meta = this._html(doc, "div");
    meta.className = "paperflow-control-meta";
    const coreBadge = this._html(doc, "span");
    coreBadge.className = "paperflow-core-badge";
    coreBadge.textContent = "正在检查 Core";
    meta.appendChild(coreBadge);
    heading.append(kicker, title, meta);
    const close = this._button(doc, "×", () => this._hide());
    close.className = "paperflow-control-close";
    close.setAttribute("aria-label", "关闭控制中心");
    header.append(heading, close);
    root.appendChild(header);
    const tabs = this._html(doc, "nav");
    tabs.className = "paperflow-control-tabs";
    tabs.setAttribute("role", "tablist");
    const content = this._html(doc, "div");
    content.className = "paperflow-control-content";
    const panels = new Map();
    const Board = this.actions.readingBoard?.();
    const activate = (key) => this._activateTab(key);
    for (const [key, label] of [[
      "analysis", "分析"
    ], [
      "board", "工作台"
    ], [
      "queue", "队列"
    ], [
      "reading", "阅读"
    ], [
      "inbox", "收件箱"
    ], [
      "subscriptions", "订阅"
    ], [
      "community", "社区"
    ], [
      "advanced", "更多"
    ]]) {
      if (key === "board" && !Board) continue;
      if (key === "queue" && !this.actions.readingQueue) continue;
      tabs.appendChild(this._tab(doc, key, label, activate));
      panels.set(key, this._panel(doc, key));
    }
    if (Board) this._board = new Board(this.Zotero, {
      clientProvider: this.clientProvider, queue: this.actions.readingQueue, identity: this.actions.readingIdentity,
      selection: () => this.reader?.selectedItem(),
      onSelected: async () => { this._activateTab("analysis"); await this.refresh(); },
    }).mount(panels.get("board"));
    const readerCard = this._html(doc, "section");
    readerCard.className = "paperflow-control-card paperflow-reading-workspace";
    const readerTitle = this._html(doc, "h3");
    readerTitle.textContent = "当前阅读工作区";
    const readerBody = this._html(doc, "div");
    readerBody.className = "paperflow-reader-workspace";
    readerCard.append(readerTitle, readerBody);
    this.reader?.mount?.(readerBody);
    panels.get("inbox").append(
      this._card(doc, "论文收件箱", "从 Core 导入论文，或继续处理当前选中的 Zotero 条目。", [
        this._button(doc, "从 Core 导入论文", () => this.actions.importPaper?.()),
        this._button(doc, "打开 Zotero Reader", async () => {
          const result = await this.reader?.open?.();
          if (!result?.ok) {
            const messages = {
              "no-selection": "请在文库中单独选择一篇论文或一个 PDF 附件。",
              "invalid-item": "请选中有效的论文条目或 PDF 附件。",
              "selection-changed": "当前条目已切换，请在目标论文上重试。",
              "no-pdf": "这篇论文没有可用的 PDF 附件，请先添加 PDF。",
              "open-failed": "无法打开 PDF，请检查附件是否已下载且可读取。",
            };
            return this.notify(messages[result?.reason] || "当前 Zotero 无法使用阅读器。");
          }
          await this.refresh();
        }),
        this._button(doc, "使用 GPT Pro 分析…", () => this.showAnalysis()),
      ]),
    );
    const replyStatus = this._html(doc, "div");
    replyStatus.className = "paperflow-receipt";
    replyStatus.setAttribute("role", "status");
    const overview = this._html(doc, "section");
    overview.className = "paperflow-control-card";
    const progress = this._progress = {
      title: this._html(doc, "div"), publication: this._html(doc, "div"), automatic: this._html(doc, "div"),
    };
    progress.title.className = "paperflow-progress-title";
    progress.title.textContent = "正在读取当前论文…";
    progress.automatic.className = "paperflow-receipt";
    progress.automatic.setAttribute("aria-live", "polite");
    progress.publication.className = "paperflow-progress-hint";
    progress.publication.textContent = "开启 ReadPaper 追问自动发布后，问答会公开。";
    const grid = this._html(doc, "div");
    grid.className = "paperflow-progress-grid";
    for (const [key, label] of [["pdf", "库中 PDF"], ["analysis", "整篇精读"], ["discussion", "本版追问"]]) {
      const cell = this._html(doc, "div");
      const name = this._html(doc, "small");
      name.textContent = label;
      progress[key] = this._html(doc, "strong");
      progress[key].textContent = "—";
      cell.append(name, progress[key]);
      grid.appendChild(cell);
    }
    progress.review = this._html(doc, "div");
    progress.review.className = "paperflow-progress-hint";
    progress.comparison = this._html(doc, "div");
    progress.checks = this._html(doc, "div");
    progress.checks.className = "paperflow-checks";
    progress.checks.hidden = true;
    progress.checks.setAttribute("aria-live", "polite");
    progress.steps = this._html(doc, "div");
    overview.append(progress.title, grid, progress.steps, progress.automatic, progress.comparison,
      progress.review, progress.publication);
    let resume = null;
    this._hasManualRetry = () => Boolean(resume);
    const saveReply = this._button(doc, "保存已复制的 GPT Pro 回复到 Vault", () => save(this.actions.saveCopiedReply));
    const retryReply = this._button(doc, "", () => { if (resume) return save(resume); });
    const dismissReply = this._button(doc, "取消", () => {
      resume = null;
      retryReply.hidden = dismissReply.hidden = true;
      saveReply.hidden = false;
      replyStatus.textContent = "已取消保存。";
    });
    retryReply.hidden = dismissReply.hidden = true;
    // A disabled fieldset also covers controls rebuilt during async refresh.
    // Queue pause and the other tabs remain available.
    const readingActions = this._readingActions = this._html(doc, "fieldset");
    readingActions.className = "paperflow-reading-actions";
    readingActions.setAttribute("aria-label", "当前论文精读操作");
    const save = async action => {
      if (this._working()) return;
      this._cancelConfirmation();
      readingActions.disabled = true;
      resume = null;
      retryReply.hidden = dismissReply.hidden = true;
      replyStatus.textContent = "正在保存…";
      try {
        const result = await action();
        if (this.root !== root) return;
        replyStatus.textContent = result.message;
        resume = result.resume;
        if (resume) {
          retryReply.textContent = result.label;
          retryReply.hidden = dismissReply.hidden = false;
        } else {
          this._clearPreview();
          await this.refresh();
        }
      } catch (error) {
        replyStatus.textContent = `保存未完成 · ${error.message || error}`;
      } finally {
        saveReply.hidden = Boolean(resume);
        readingActions.disabled = false;
      }
    };
    const provider = this._html(doc, "select");
    provider.setAttribute("aria-label", "GPT Pro 已连接的网页服务");
    for (const [value, label] of [["chatgpt-web", "ChatGPT"], ["deepseek-web", "DeepSeek"], ["gemini-web", "Gemini"]]) {
      const option = this._html(doc, "option");
      option.value = value;
      option.textContent = label;
      provider.appendChild(option);
    }
    provider.value = this.actions.gptProvider?.() || "chatgpt-web";
    this._provider = provider;
    provider.addEventListener("change", () => {
      this._cancelConfirmation();
      this._renderProgress();
    });
    const prepare = this._button(doc, "准备 GPT Pro 精读", () => this._prepare(false));
    this._working = () => Boolean(readingActions.disabled);
    this._prepare = async direct => {
      if (this._working()) return;
      this._cancelConfirmation();
      if (resume) {
        replyStatus.textContent = "还有一份待确认的回复，请先完成保存或取消。";
        return;
      }
      readingActions.disabled = true;
      replyStatus.textContent = "正在核对当前论文和 PDF，准备精读提示词…";
      try {
        if (direct) provider.value = this.actions.gptProvider?.() || "chatgpt-web";
        const message = await this.actions.prepareGptPro(provider.value);
        if (this.root !== root || root.hidden) return;
        // The guide owns these instructions. Reopening the panel later must
        // not tell a reader to submit a prompt that may already be archived.
        replyStatus.textContent = "";
        this._hide();
        this._showGuide(win, message);
      } catch (error) {
        replyStatus.textContent = `准备未完成 · ${error.message || error}`;
      } finally {
        readingActions.disabled = false;
      }
    };
    const primary = this._primary = {
      reset: this._button(doc, "重新关联本篇…", () => this._runReading("planReadingAction",
        { ...this._target(), sha256: this.reader.state?.paper?.system_content_hash,
          sourceVersion: this.reader.state?.paper?.paper_arxiv_version, kind: "reset" })),
      upgrade: this._button(doc, "核对新版", () => this._askVersionChange()),
      start: this._button(doc, "立即精读", () => this._askReading(false)),
      view: this._button(doc, "查看精读", () => this._runReading("viewReading", this._target())),
      follow: this._button(doc, "继续追问", () => this._runReading("continueReading", this._target())),
      reanalyze: this._button(doc, "重新分析", () => this._askReading(true)),
      confirmation: this._html(doc, "div"),
    };
    primary.reset.hidden = primary.upgrade.hidden = primary.view.hidden = primary.follow.hidden = primary.reanalyze.hidden = primary.confirmation.hidden = true;
    primary.confirmation.className = "paperflow-confirm";
    const preview = this._preview = {
      box: this._html(doc, "details"), title: this._html(doc, "summary"), body: this._html(doc, "pre"),
      source: this._html(doc, "details"), properties: this._html(doc, "pre"),
    };
    preview.box.hidden = true;
    preview.box.className = "paperflow-preview";
    preview.body.tabIndex = 0;
    const sourceTitle = this._html(doc, "summary");
    sourceTitle.textContent = "来源与属性";
    preview.source.append(sourceTitle, preview.properties);
    preview.box.append(preview.title, preview.body, preview.source);
    if (this.actions.openObsidian) preview.box.appendChild(this._button(doc, "在 Obsidian 打开", () =>
      this._runReading("openObsidian", this._target())));
    if (panels.has("queue")) panels.get("queue").append(...this._queueCard(doc));
    panels.get("analysis").appendChild(readingActions);
    readingActions.append(
      overview,
      this._card(doc, "论文精读", "核对当前论文与 GPT Pro 网页服务。发送前会再次确认。", [
        provider, primary.start, primary.upgrade, primary.view, primary.follow, primary.reanalyze,
        this._button(doc, "刷新分析状态", () => this.refresh()),
        ...(this.actions.inspectReading ? [this._button(doc, "连接自检", () =>
          this._runReading("inspectReading", this._target()))] : []),
        ...(this.actions.openReadingSidebar ? [this._button(doc, "打开 GPT 侧栏", () =>
          this._runReading("openReadingSidebar", this._target()))] : []),
        primary.reset, progress.checks, primary.confirmation, replyStatus, retryReply, dismissReply, preview.box,
      ]),
      this._card(doc, "手动复制与导入", "在 GPT Pro 选择「PDF 全文」或手动附上 PDF，再粘贴提示词并发送。回复未自动归档时，复制完整 JSON 手动保存。", [
        prepare, saveReply,
        this._button(doc, "附加 AI Markdown", () => this.actions.attachAiMarkdown?.()),
      ]),
    );
    panels.get("reading").append(readerCard);
    panels.get("subscriptions").append(
      this._card(doc, "订阅 Inbox", "同步可信来源并确认是否导入 Zotero。", [
        this._button(doc, "同步订阅", () => this.actions.syncSubscriptions?.()),
        this._button(doc, "查看 Inbox", () => this.actions.subscriptionInbox?.()),
      ]),
    );
    panels.get("community").append(
      this._card(doc, "社区与标注", "远程内容只读；发布个人标注前先预览。", [
        this._button(doc, "预览社区发布", () => this.actions.communityPreview?.()),
        this._button(doc, "打开社区记录", () => this.actions.communityOpen?.()),
      ]),
    );
    panels.get("advanced").append(
      this._card(doc, "诊断与设置", "低频操作和连接问题集中在这里。", [
        this._button(doc, "刷新状态", () => this.refresh()),
        this._button(doc, "用 Core 后端分析选中论文", () => this.actions.analyze?.()),
        this._button(doc, "连接 Core", () => this.actions.configureCore?.()),
        this._button(doc, "打开 PaperFlow 设置", () => this.Zotero.Utilities.Internal.openPreferences("paperflow-zotero-preferences")),
      ]),
    );
    this.jobStatus = this._html(doc, "p");
    this.jobStatus.style.whiteSpace = "pre-line";
    this.jobStatus.textContent = "正在读取作业状态…";
    panels.get("advanced").append(this._card(doc, "作业状态与恢复", "分析失败时，选择对应论文后使用更多页的“用 Core 后端分析选中论文”重试；已有 PDF 可复用。AI 附件缺失时使用“附加 AI Markdown”。"));
    panels.get("advanced").append(this.jobStatus);
    content.append(...panels.values());
    root.append(tabs, content);
    (doc.body || doc.documentElement).appendChild(root);
    this.root = root;
    this.coreBadge = coreBadge;
    this.replyStatus = replyStatus;
    if (typeof win.addEventListener === "function") {
      this._onKeyDown = (event) => {
        if (event.key === "Escape" && this.root && !this.root.hidden) {
          // Like the close button, keep an in-flight action or a pending
          // clipboard confirmation alive until it is saved or cancelled.
          this._hide();
        }
      };
      win.addEventListener("keydown", this._onKeyDown);
    }
    this._watchSelection(win);
    this.refresh();
    return true;
  }

  async refresh() {
    const root = this.root;
    if (!root) return;
    const token = this._refreshToken = Symbol();
    const stale = () => this.root !== root || this._refreshToken !== token;
    const client = this.clientProvider();
    if (this.reader) {
      const item = await this.reader.selectedItem?.();
      if (stale()) return;
      this._item = item;
      const refreshing = this.reader.refresh(String(item?.key || item?.id || ""));
      this._renderProgress();
      await refreshing;
      if (!stale()) this._renderProgress();
    }
    if (stale()) return;
    if (this._queue) await this.refreshQueue();
    if (stale()) return;
    if (!client) {
      this.root.dataset.core = "offline";
      if (this.coreBadge) this.coreBadge.textContent = "Core 未连接";
      if (this.jobStatus) this.jobStatus.textContent = "Core 未连接，无法读取作业状态。";
      return;
    }
    try {
      const health = await client.health();
      if (stale()) return;
      if (!health?.ok) throw new Error("Core 不可用");
      const jobs = await client.jobs(20);
      if (stale()) return;
      this.root.dataset.core = "online";
      if (this.coreBadge) this.coreBadge.textContent = "Core 已连接";
      if (this.jobStatus) this.jobStatus.textContent = client.constructor.summarizeJobs(jobs?.jobs).message;
    } catch (error) {
      if (stale()) return;
      this.root.dataset.core = "offline";
      if (this.coreBadge) this.coreBadge.textContent = "Core 连接异常";
      if (this.jobStatus) this.jobStatus.textContent = error.message || String(error);
    }
  }

  close() {
    this._hide();
    this._dismissGuide();
    const win = this._window();
    if (this._onKeyDown && typeof win?.removeEventListener === "function") {
      win.removeEventListener("keydown", this._onKeyDown);
    }
    this._onKeyDown = null;
    if (this.root?.parentNode) this.root.parentNode.removeChild(this.root);
    this.root = null;
    this.coreBadge = null;
    this.replyStatus = null;
    this._progress = this._prepare = this._working = this._hasManualRetry = null;
    this._queue = this._queueState = this._primary = this._provider = this._preview = this._item = null;
    this._readingActions = this._board = null;
    this.jobStatus = null;
  }
}

globalThis.PaperFlowControlCenter = PaperFlowControlCenter;
