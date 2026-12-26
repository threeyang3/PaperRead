/* Read-only dashboard. Resolve only the current paper, queued items and one
 * page of explicit Core links. Selecting a row never opens a PDF or submits. */
"use strict";

(() => {
  const keyOK = key => typeof key === "string" && /^[A-Z0-9]{8}$/.test(key);
  const filters = {
    all: "全部", pending: "待精读", active: "进行中", material: "待补材料",
    experiment: "实验复核", review: "待复核", complete: "已完成", newer: "有新版", recent: "最近追问",
  };
  const states = {
    queued: "排队中", downloading: "等待下载", returning: "等待切回原文", preparing: "准备中",
    waiting: "等待回复", review: "等待核对回执", retrying: "等待重试", failed: "任务失败",
  };
  const beijing = new Intl.DateTimeFormat("sv-SE", {
    timeZone: "Asia/Shanghai", year: "numeric", month: "2-digit", day: "2-digit",
    hour: "2-digit", minute: "2-digit", hourCycle: "h23",
  });

  function describe(item, identity, record, job, selected) {
    const tags = new Set(["all"]);
    const status = record?.analysis_status;
    const currentVersion = record?.version;
    const newer = identity.uid?.startsWith("arxiv:") && identity.version > currentVersion;
    const labels = [];
    if (selected) labels.push("当前");
    if (currentVersion) labels.push("v" + currentVersion);
    if (newer) {
      tags.add("newer");
      labels.push("条目标注 v" + identity.version);
    }
    if (job) labels.push(states[job.status]);
    if (status === "running" || job && !["failed", "review"].includes(job.status)) {
      tags.add("active");
      if (!job) labels.push("Core 分析中");
    }
    if (status === "complete") {
      tags.add("complete");
      labels.push("已完成");
    } else if (!tags.has("active") && job?.status !== "review") {
      tags.add("pending");
      if (!job) labels.push(status === "failed" ? "分析失败" : record ? "待精读" : "待确认");
    }
    if (record?.needs_material || job?.status === "downloading") {
      tags.add("material");
      labels.push(record?.pdf_ready === false ? "库中缺少 PDF" : "待补材料");
    }
    if (record?.needs_review || ["review", "failed"].includes(job?.status) || status === "failed") {
      tags.add("review");
      if (record?.needs_experiment_review) {
        tags.add("experiment");
        labels.push("实验待复核");
      } else if (record?.needs_review) labels.push("原文待复核");
    }
    const recent = Date.parse(record?.discussion_latest) || 0;
    if (record?.discussion_count > 0) {
      tags.add("recent");
      const turns = (record.discussion_truncated ? "至少 " : "") + record.discussion_count + " 轮追问";
      labels.push(recent && !record.discussion_truncated ? turns + " · " + beijing.format(recent) : turns);
    }
    return { key: item.key, id: item.id, uid: identity.uid, selected, tags,
      title: item.getField("title") || identity.uid || item.key, labels,
      recent: record?.discussion_truncated ? 0 : recent };
  }

  class PaperFlowReadingBoard {
    constructor(zotero, options) {
      this.Zotero = zotero;
      this.options = options;
    }

    element(tag, text = "") {
      const doc = this.panel.ownerDocument;
      const node = doc.createElementNS
        ? doc.createElementNS("http://www.w3.org/1999/xhtml", tag)
        : doc.createElement(tag);
      node.textContent = text;
      return node;
    }

    button(title, action) {
      const button = this.element("button", title);
      button.type = "button";
      button.addEventListener("click", action);
      return button;
    }

    mount(panel) {
      this.panel = panel;
      const card = this.element("section");
      card.className = "paperflow-control-card paperflow-board";
      const style = this.element("style", `
        .paperflow-board .paperflow-board-filter{display:flex;flex-wrap:wrap;gap:4px;margin:10px 0}
        .paperflow-board .paperflow-board-filter button{margin:0;padding:5px 8px}
        .paperflow-board .paperflow-board-filter button[aria-pressed=false]{background:transparent;border-color:var(--pf-line);color:inherit}
        .paperflow-board .paperflow-board-filter button[aria-pressed=true]{background:var(--pf-accent);color:#071426}
        .paperflow-board .paperflow-board-search{box-sizing:border-box;width:100%;font:inherit;padding:6px 9px;border-radius:6px;border:1px solid var(--pf-line);background:transparent;color:inherit}
        .paperflow-board .paperflow-board-list{max-height:38vh;overflow:auto}
        .paperflow-board .paperflow-board-list button{width:100%;text-align:left;margin:0;padding:10px 4px;background:transparent;color:inherit;overflow-wrap:anywhere;border:0;border-top:1px solid var(--pf-line);border-radius:0}
        .paperflow-board .paperflow-board-list button:hover{background:color-mix(in srgb,currentColor 6%,transparent)}
        .paperflow-board .paperflow-board-list small{display:block;line-height:1.5;opacity:.78;font-weight:400;margin-top:4px}
      `);
      const group = this.element("div");
      group.className = "paperflow-board-filter";
      group.setAttribute("role", "group");
      group.setAttribute("aria-label", "按阅读状态筛选");
      this.filters = new Map();
      for (const key of Object.keys(filters)) {
        const button = this.button(filters[key], () => { this.filter = key; this.render(); });
        this.filters.set(key, button);
        group.appendChild(button);
      }
      this.search = this.element("input");
      this.search.className = "paperflow-board-search";
      this.search.type = "search";
      this.search.placeholder = "按标题或论文编号搜索已加载的条目";
      this.search.setAttribute("aria-label", this.search.placeholder);
      this.search.addEventListener("input", () => this.render());
      this.status = this.element("p");
      this.status.setAttribute("role", "status");
      this.list = this.element("div");
      this.list.className = "paperflow-board-list";
      this.reload = this.button("刷新工作台", () => this.refresh());
      this.more = this.button("加载下一批", () => this.refresh(true));
      card.append(style, this.element("h3", "阅读工作台"),
        this.element("p", "个人文库 · 当前论文、精读队列与已关联条目。点标题查看分析，不会发送。时间为北京时间。"),
        this.search, group, this.status, this.list, this.reload, this.more);
      panel.appendChild(card);
      this.clear();
      return this;
    }

    clear() {
      this.token = null;
      this.filter = "all";
      this.client = null;
      this.after = "";
      this.records = new Map();
      this.rows = [];
      this.warning = "";
      this.status.textContent = this.list.textContent = this.search.value = "";
      this.more.hidden = true;
      this.reload.disabled = false;
    }

    async lookup(key) {
      const items = this.Zotero.Items;
      const item = await (items.getByLibraryAndKeyAsync || items.getByLibraryAndKey)
        .call(items, this.libraryID, key);
      return item?.key === key && item.libraryID === this.libraryID && item.isRegularItem?.() &&
        !item.deleted ? item : null;
    }

    valid(token) {
      return this.token === token && !this.panel.hidden && this.libraryID === this.Zotero.Libraries.userLibraryID &&
        this.client === this.options.clientProvider();
    }

    async refresh(append = false) {
      if (this.panel.hidden || append && !this.after) return;
      const token = this.token = Symbol();
      const client = this.options.clientProvider();
      const library = this.Zotero.Libraries?.userLibraryID;
      if (!append || client !== this.client || library !== this.libraryID) {
        this.records.clear();
        this.after = "";
      }
      this.client = client;
      this.libraryID = library;
      this.list.textContent = "";
      this.rows = [];
      this.status.textContent = "正在读取已关联条目…";
      this.reload.disabled = this.more.disabled = true;
      try {
        if (!Number.isSafeInteger(library) || library < 1) throw Error();
        const selected = await this.options.selection();
        if (!this.valid(token)) return;
        const focus = selected?.libraryID === library && keyOK(selected.key) ? selected.key : "";
        const warnings = [];
        const after = await this.loadPage(client, library, focus, warnings, token);
        if (!this.valid(token)) return;
        this.after = after;
        const jobs = new Map();
        try {
          const queue = await this.options.queue?.();
          for (const job of queue?.jobs || []) {
            if (job.libraryID === library && keyOK(job.itemKey) && Object.hasOwn(states, job.status))
              jobs.set(job.itemKey, job);
          }
        } catch (_) { warnings.push("精读队列暂不可用。"); }
        if (!this.valid(token)) return;
        const keys = new Set([...this.records.keys(), ...jobs.keys()]);
        if (focus) keys.add(focus);
        const rows = [];
        for (const key of keys) {
          try {
            const item = await this.lookup(key);
            if (!this.valid(token)) return;
            if (!item) continue;
            const identity = this.options.identity(item);
            const record = this.records.get(key);
            const job = jobs.get(key);
            // A reused Zotero key must not inherit a previous paper's status.
            const linked = record?.paper_uid === identity.uid ? record : null;
            const pending = job?.uid === identity.uid ? job : null;
            if (linked || pending || key === focus) {
              rows.push(describe(item, identity, linked, pending, key === focus));
            }
          } catch (_) { /* Skip a removed or unloaded item without losing its neighbours. */ }
        }
        if (!this.valid(token)) return;
        this.rows = rows;
        this.warning = warnings.join(" ");
        this.render();
      } catch (_) {
        if (this.token === token) this.status.textContent = "无法读取工作台，请刷新后重试。";
      } finally {
        if (this.token === token) {
          this.more.hidden = !this.after;
          this.reload.disabled = this.more.disabled = false;
        }
      }
    }

    async loadPage(client, library, focus, warnings, token) {
      try {
        const page = await client.readingBoard(library, this.after, focus);
        if (!this.valid(token)) return "";
        if (!page?.ok || !Array.isArray(page.items)) throw Error();
        if (!page.indexed) warnings.push("暂无可用的关联索引。");
        for (const row of page.items) {
          if (keyOK(row.item_key) && row.paper_uid) this.records.set(row.item_key, row);
        }
        return keyOK(page.next) && page.next > this.after ? page.next : "";
      } catch (_) {
        warnings.push("Core 工作台暂不可用，请检查连接和版本。");
        return this.after;
      }
    }

    render() {
      const term = this.search.value.trim().toLowerCase();
      const rows = this.rows.filter(row => !term || (row.title + " " + row.uid).toLowerCase().includes(term));
      for (const [key, button] of this.filters) {
        button.textContent = filters[key] + " " + rows.filter(row => row.tags.has(key)).length;
        button.setAttribute("aria-pressed", String(this.filter === key));
      }
      const visible = rows.filter(row => row.tags.has(this.filter)).sort((a, b) =>
        this.filter === "recent" ? b.recent - a.recent : Number(b.selected) - Number(a.selected) ||
          Number(b.tags.has("active")) - Number(a.tags.has("active")));
      this.list.textContent = "";
      this.list.scrollTop = 0;
      const message = visible.length ? `显示 ${visible.length} 篇，已加载 ${this.rows.length} 篇。` : "当前筛选下暂无论文。";
      this.status.textContent = [this.warning, message, this.after && "还有条目可加载。"].filter(Boolean).join(" ");
      const token = this.token;
      for (const row of visible) {
        const button = this.button("", () => this.open(row, token));
        button.append(this.element("strong", row.title), this.element("small", row.labels.join(" · ")));
        this.list.appendChild(button);
      }
    }

    async open(row, token) {
      try {
        if (!this.valid(token)) throw Error();
        const item = await this.lookup(row.key);
        if (!this.valid(token) || item?.id !== row.id || this.options.identity(item).uid !== row.uid) throw Error();
        const win = this.Zotero.getMainWindow();
        win.Zotero_Tabs.select("zotero-pane");
        await win.ZoteroPane.selectItem(item.id);
        const selection = await this.options.selection();
        if (!this.valid(token) || selection?.id !== row.id || selection.libraryID !== this.libraryID) throw Error();
        await this.options.onSelected();
      } catch (_) {
        if (token === this.token) this.status.textContent = "条目或文库已变化，请刷新工作台。";
      }
    }
  }

  globalThis.PaperFlowReadingBoard = PaperFlowReadingBoard;
  if (typeof module !== "undefined") module.exports = { PaperFlowReadingBoard };
})();
