/* Public Zotero Reader adapter. No private database or DOM assumptions. */

"use strict";

class PaperFlowReaderIntegration {
  constructor(zotero, options = {}) {
    this.Zotero = zotero;
    this.clientProvider = options.clientProvider || (() => null);
    this.notify = options.notify || (() => {});
    this.container = null;
    this.itemKey = "";
    this.state = null;
  }

  capabilities() {
    return {
      publicReader: Boolean(this.Zotero && this.Zotero.Reader),
      itemSelection: Boolean(this.Zotero?.getMainWindow?.()?.ZoteroPane?.getSelectedItems),
      itemPane: Boolean(this.Zotero?.ItemPaneManager),
    };
  }

  async _item(id) {
    if (!id) return null;
    const items = this.Zotero?.Items;
    const item = await items?.getAsync?.(id) || items?.get?.(id);
    return Array.isArray(item) ? item[0] : item;
  }

  _isPdf(item) {
    return Boolean(item?.id && !item.deleted && item.isPDFAttachment?.());
  }

  async _selection(explicitItem) {
    const win = this.Zotero?.getMainWindow?.();
    const tab = win?.Zotero_Tabs?.selectedID;
    const active = tab && tab !== "zotero-pane" && this.Zotero?.Reader?.getByTabID?.(tab);
    let item = explicitItem;
    if (active) {
      item = await this._item(active.itemID);
    } else if (!item) {
      const selection = win?.ZoteroPane?.getSelectedItems?.() || [];
      if (selection.length !== 1) return { reason: "no-selection" };
      item = selection[0];
    }
    if (this._isPdf(item)) {
      const paper = item.parentItem || await this._item(item.parentID || item.parentItemID);
      if (paper?.deleted || (paper && !paper.isRegularItem?.())) return { reason: "invalid-item" };
      return { paper, attachment: item };
    }
    if (active || item?.deleted || !item?.isRegularItem?.()) return { reason: "invalid-item" };
    return { paper: item };
  }

  async selectedItem() {
    try {
      return (await this._selection()).paper || null;
    } catch (error) {
      this.Zotero?.debug?.(`PaperFlow Reader selection failed: ${error}`);
      return null;
    }
  }

  async open(item) {
    if (typeof this.Zotero?.Reader?.open !== "function") {
      return { ok: false, reason: "reader-api-unavailable" };
    }
    try {
      const { paper, attachment, reason } = await this._selection(item);
      if (reason) return { ok: false, reason };
      let pdf = attachment;
      if (!pdf) {
        for (const id of paper.getAttachments?.() || []) {
          const candidate = await this._item(id);
          if (!this._isPdf(candidate)) continue;
          const parentID = candidate.parentID || candidate.parentItemID || candidate.parentItem?.id;
          if (parentID && parentID !== paper.id) continue;
          pdf = candidate;
          break;
        }
      }
      if (!pdf) return { ok: false, reason: "no-pdf" };
      // Attachment lookup can outlive the tab or library selection that initiated it.
      const current = await this._selection(item);
      if (current.reason || current.paper?.id !== paper?.id || current.attachment?.id !== attachment?.id) {
        return { ok: false, reason: "selection-changed" };
      }
      const opened = await this.Zotero.Reader.open(pdf.id);
      if (opened === false || opened === null) return { ok: false, reason: "open-failed" };
      return { ok: true, mode: "reader" };
    } catch (error) {
      this.Zotero?.debug?.(`PaperFlow Reader open failed: ${error}`);
      return { ok: false, reason: "open-failed" };
    }
  }

  mount(container) {
    this.container = container;
    this.render();
    return this;
  }

  async refresh(itemKey) {
    const key = String(itemKey || "");
    const changed = this.itemKey !== key;
    this.itemKey = key;
    const token = (this._refreshToken = (this._refreshToken || 0) + 1);
    const client = this.clientProvider();
    if (!client || !key) {
      this.state = key ? { ok: false, linked: false, diagnostics: { core: "offline" } } : null;
      this.render();
      return this.state;
    }
    if (changed && this.state) {
      this.state = null;
      this.render();
    }
    let nextState;
    try {
      nextState = await client.itemWorkspace(key);
    } catch (error) {
      nextState = { ok: false, linked: false, error: String(error?.message || error), diagnostics: { core: "offline" } };
    }
    if (this._refreshToken !== token || this.itemKey !== key) {
      return this.state;
    }
    this.state = nextState;
    this.render();
    return this.state;
  }

  _text(value, fallback = "—") {
    const text = String(value ?? "").trim();
    return text || fallback;
  }

  readingSummary() {
    const state = this.state || {};
    const paper = state.paper || {};
    const uid = paper.paper_uid || state.paper_uid || "";
    const info = state.reading_status;
    const status = info?.analysis_status || state.analysis?.status || paper.ai_analysis_status;
    const count = info?.discussion_count;
    const waiting = info?.publication_pending;
    const linked = Boolean(uid && state.linked !== false);
    const version = Number(paper.paper_arxiv_version);
    const prepared = info?.handoff_prepared && status === "pending";
    let analysis = prepared ? "已生成提示词" : "待精读";
    if (status === "complete") analysis = "已完成";
    else if (status === "running") analysis = "分析中";
    else if (status === "failed") analysis = "分析失败";
    else if (status === "analysis-unavailable") analysis = "分析不可读";
    else if (count > 0 && !prepared) analysis = "仅有追问";
    const offline = state.error || state.diagnostics?.core === "offline";
    const noPaper = !this.itemKey ? "请在文库中单选论文，或打开一份 PDF。"
      : offline ? "无法读取论文状态，请检查 Core 连接。"
      : !this.state ? "正在读取论文…" : "尚未关联论文库，可从当前 PDF 准备精读。";
    let publication = "公开发布状态未知，请先核对 ReadPaper 设置。";
    if (info?.publication_enabled === false) {
      publication = waiting > 0 ? `自动发布已暂停，保留 ${waiting} 条待发追问。` : "追问自动发布未开启。";
    } else if (info?.publication_enabled === true) {
      publication = "本库会向 ReadPaper 公开发布追问和回复。";
      if (info.publication_failed) publication += waiting > 0
        ? ` 本篇发布失败，${waiting} 条待发布。` : " 本篇最近一次发布失败，请检查发布队列。";
      else if (waiting > 0) publication += ` 本篇有 ${waiting} 条待发布。`;
      else if (info.publication_last_success) publication += " 本篇最近一条发布回执成功。";
    }
    return {
      uid: linked ? uid : "", linked, publication, failed: Boolean(info?.publication_failed),
      title: linked ? this._text(paper.paper_title_display || paper.paper_title, uid) : noPaper,
      pdf: !linked || !info ? "待确认" : info.pdf_ready
        ? (version > 0 ? `v${version} 已下载` : "本地已有") : "未就绪",
      analysis: linked ? analysis : "—",
      discussion: linked && Number.isInteger(count) ? `${count} 轮` : "—",
    };
  }

  _html(doc, tag) {
    return typeof doc.createElementNS === "function"
      ? doc.createElementNS("http://www.w3.org/1999/xhtml", tag)
      : doc.createElement(tag);
  }

  _row(doc, label, value) {
    const row = this._html(doc, "div");
    row.className = "paperflow-reader-row";
    const labelNode = this._html(doc, "span");
    labelNode.className = "paperflow-reader-label";
    labelNode.textContent = label;
    const valueNode = this._html(doc, "span");
    valueNode.className = "paperflow-reader-value";
    valueNode.textContent = this._text(value);
    row.append(labelNode, valueNode);
    return row;
  }

  render() {
    if (!this.container || !this.container.ownerDocument) return;
    const doc = this.container.ownerDocument;
    while (this.container.firstChild) this.container.firstChild.remove();
    const state = this.state || {};
    const reading = this.readingSummary();
    const title = this._html(doc, "h2");
    title.className = "paperflow-reader-title";
    title.textContent = reading.title;
    this.container.appendChild(title);
    if (reading.uid) {
      const identity = this._html(doc, "small");
      identity.textContent = `${reading.uid}${state.item_key ? ` · Zotero ${state.item_key}` : ""}`;
      this.container.appendChild(identity);
    }
    const analysis = state.analysis || {};
    const annotations = state.annotations || {};
    const feynman = state.feynman || {};
    this.container.append(
      this._row(doc, "库中 PDF", reading.pdf),
      this._row(doc, "整篇精读", `${reading.analysis}${analysis.provider ? ` · ${analysis.provider}` : ""}`),
      this._row(doc, "当前版本追问", reading.discussion),
      this._row(doc, "ReadPaper", reading.publication),
      ...(analysis.model ? [this._row(doc, "模型", analysis.model)] : []),
      this._row(doc, "标注", `${annotations.active_count ?? annotations.count ?? 0} 条有效标注`),
      this._row(doc, "费曼", `${feynman.answered_count ?? 0}/${feynman.question_count ?? 0} 已回答`),
      this._row(doc, "订阅", this._text(state.subscription?.status, "未订阅")),
      this._row(doc, "社区", `${state.community?.count ?? 0} 条贡献`),
    );
    const summary = analysis.summary?.ai_summary_short || analysis.summary?.ai_one_sentence_summary;
    if (summary) {
      const block = this._html(doc, "blockquote");
      block.className = "paperflow-reader-summary";
      block.textContent = String(summary);
      this.container.appendChild(block);
    }
    if (state.error) {
      const error = this._html(doc, "div");
      error.className = "paperflow-reader-error";
      error.textContent = state.error;
      this.container.appendChild(error);
    }
  }
}

globalThis.PaperFlowReaderIntegration = PaperFlowReaderIntegration;
