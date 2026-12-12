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
      const now = Date.now();
      if (now - last < 50) return;
      last = now;
      handler(event);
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
  }

  async showAnalysis({ prepare = false } = {}) {
    this._activateTab("analysis");
    if (prepare) return this._prepare?.(true);
  }

  _dismissGuide() {
    this._guide?.remove?.();
    this._guide = null;
    this._window()?.clearTimeout?.(this._guideTimer);
    this._guideTimer = null;
  }

  _hide() {
    if (this.root) this.root.hidden = true;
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
        // Poll Core only for a selection change or a job awaiting a receipt.
        if (key !== this.reader.itemKey || (++ticks % 6 === 0 &&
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
    fields.automatic.textContent = info.uid ? this.actions.readerDiscussionStatus?.(info.uid) || "" : "";
    if (fields.itemKey !== this.reader.itemKey && !this._hasManualRetry?.() && !this._working?.()) {
      this.replyStatus.textContent = "";
    }
    fields.itemKey = this.reader.itemKey;
  }

  open() {
    const win = this._window();
    if (!win || !win.document) return false;
    this._dismissGuide();
    if (this.root && this.root.isConnected) {
      this.root.hidden = false;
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
        .paperflow-control-tabs{display:grid;grid-template-columns:repeat(6,1fr);gap:2px;padding:9px 12px 0;border-bottom:1px solid var(--pf-line);margin:0}
        .paperflow-control-tab{appearance:none;border:0;border-bottom:2px solid transparent;background:transparent;color:inherit;padding:9px 4px 10px;white-space:nowrap;cursor:pointer;font:inherit;font-size:11px;opacity:.58}
        .paperflow-control-tab:hover{opacity:.9}
        .paperflow-control-tab.is-active{font-weight:750;opacity:1;border-bottom-color:var(--pf-accent)}
        .paperflow-control-content{padding:14px}
        .paperflow-control-panel{display:grid;gap:10px;min-height:140px}
        .paperflow-control-panel[hidden]{display:none}
        .paperflow-control-card{display:block;padding:15px;border:1px solid var(--pf-line);border-radius:10px;background:color-mix(in srgb,currentColor 3%,transparent)}
        .paperflow-control-card h3{margin:0 0 5px;font-size:14px}
        .paperflow-control-card p{margin:0 0 12px;font-size:11px;line-height:1.5;opacity:.62}
        .paperflow-control-card button{appearance:none;margin:3px 5px 3px 0;padding:7px 10px;border:1px solid var(--pf-line);border-radius:7px;background:transparent;color:inherit;font:inherit;font-size:11px;font-weight:650;cursor:pointer}
        .paperflow-control-card button:first-of-type{border-color:transparent;background:var(--pf-accent);color:#071426}
        .paperflow-control-card button:hover{filter:brightness(1.08)}
        .paperflow-reader-row{display:flex;justify-content:space-between;gap:12px;padding:6px 0;border-bottom:1px solid var(--pf-line);font-size:11px}
        .paperflow-reader-label{opacity:.7;flex-shrink:0}.paperflow-reader-value{font-weight:650;text-align:right;overflow-wrap:anywhere}
        .paperflow-control-card button:disabled{opacity:.55;cursor:wait}
        .paperflow-control-card button[hidden],.paperflow-control-content button[hidden]{display:none}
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
    const activate = (key) => this._activateTab(key);
    for (const [key, label] of [[
      "analysis", "分析"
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
      tabs.appendChild(this._tab(doc, key, label, activate));
      panels.set(key, this._panel(doc, key));
    }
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
    overview.append(progress.title, grid, progress.publication, progress.automatic);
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
    const save = async action => {
      if (saveReply.disabled || prepare.disabled) return;
      saveReply.disabled = true;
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
        } else await this.refresh();
      } catch (error) {
        replyStatus.textContent = `保存未完成 · ${error.message || error}`;
      } finally {
        saveReply.hidden = Boolean(resume);
        saveReply.disabled = false;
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
    const prepare = this._button(doc, "准备 GPT Pro 精读", () => this._prepare(false));
    this._working = () => Boolean(saveReply.disabled || prepare.disabled);
    this._prepare = async direct => {
      if (this._working()) return;
      if (resume) {
        replyStatus.textContent = "还有一份待确认的回复，请先完成保存或取消。";
        return;
      }
      prepare.disabled = provider.disabled = true;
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
        prepare.disabled = provider.disabled = false;
      }
    };
    panels.get("analysis").append(
      overview,
      this._card(doc, "整篇精读", "选择 GPT Pro 对应的网站。准备后，在右侧 GPT 上传 PDF，粘贴提示词并发送。普通追问可直接在侧栏提问。", [
        provider, prepare, this._button(doc, "刷新分析状态", () => this.refresh()),
        replyStatus, retryReply, dismissReply,
      ]),
      this._card(doc, "导入与附件", "侧栏回复通过核验后会自动归档。未归档时，可复制完整 JSON 手动保存。", [
        saveReply,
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
      const refreshing = this.reader.refresh(String(item?.key || item?.id || ""));
      this._renderProgress();
      await refreshing;
      if (!stale()) this._renderProgress();
    }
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
    this.jobStatus = null;
  }
}

globalThis.PaperFlowControlCenter = PaperFlowControlCenter;
