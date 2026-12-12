"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

function load(file, name) {
  const sandbox = { console, setTimeout, clearTimeout };
  vm.runInNewContext(fs.readFileSync(path.resolve(__dirname, file), "utf8"), sandbox, { filename: name });
  return sandbox;
}

async function main() {
  const readerSandbox = load("../../integrations/zotero-paperflow/src/reader.js", "reader.js");
  const controlSandbox = load("../../integrations/zotero-paperflow/src/control-center.js", "control-center.js");
  const selected = { key: "ITEM0001", id: 11, isRegularItem: () => true, getAttachments: () => [12, 13, 14, 15] };
  const other = { key: "ITEM0002", id: 21, isRegularItem: () => true, getAttachments: () => [22, 23] };
  const pdf = (id, parentItem) => ({ id, parentItem, isPDFAttachment: () => true });
  const items = new Map([
    [11, selected], [12, { id: 12, isPDFAttachment: () => false }],
    [13, { ...pdf(13, selected), deleted: true }], [14, pdf(14, other)], [15, pdf(15, selected)],
    [21, other], [22, pdf(22, other)], [23, { id: 23, parentID: 21, isPDFAttachment: () => true }],
  ]);
  const tabs = { selectedID: "zotero-pane" };
  let selectionItems = [selected];
  const opened = [];
  const zotero = {
    Items: { getAsync: async id => items.get(id) },
    Reader: {
      getByTabID: id => id === "reader" ? { itemID: 23 } : id === "non-pdf" ? { itemID: 12 } : null,
      open: async id => { opened.push(id); },
    },
    getMainWindow: () => ({ Zotero_Tabs: tabs, ZoteroPane: { getSelectedItems: () => selectionItems } }),
  };
  const reader = new readerSandbox.PaperFlowReaderIntegration(zotero, {
    clientProvider: () => ({
      itemWorkspace: async () => ({ ok: true, item_key: "ITEM0001", paper: { paper_uid: "arxiv:2504.16054", paper_title_display: "π₀.₅" }, analysis: { status: "complete", provider: "chatgpt-web", model: "gpt-6-2-thinking" } }),
    }),
  });
  assert.equal(JSON.stringify(reader.capabilities()), JSON.stringify({ publicReader: true, itemSelection: true, itemPane: false }));
  assert.equal(await reader.selectedItem(), selected);
  assert.equal((await reader.open(selected)).ok, true);
  assert.deepEqual(opened, [15], "only a live PDF under the selected parent may open");
  tabs.selectedID = "reader";
  assert.equal(await reader.selectedItem(), other);
  assert.equal((await reader.open()).ok, true);
  assert.deepEqual(opened, [15, 23], "the active Reader wins over a stale library selection and sibling PDFs");
  tabs.selectedID = "non-pdf";
  assert.equal((await reader.open()).ok, false);
  assert.equal(await reader.selectedItem(), null);
  tabs.selectedID = "zotero-pane";
  selectionItems = [items.get(23)];
  assert.equal(await reader.selectedItem(), other);
  assert.equal((await reader.open()).ok, true);
  for (const selection of [[], [selected, other], [items.get(12)], [items.get(13)]]) {
    selectionItems = selection;
    assert.equal((await reader.open()).ok, false);
  }
  assert.deepEqual(opened, [15, 23, 23]);
  selectionItems = [selected];
  const opening = reader.open();
  selectionItems = [other];
  assert.equal((await opening).reason, "selection-changed");
  assert.deepEqual(opened, [15, 23, 23]);
  selectionItems = [selected];
  const state = await reader.refresh("ITEM0001");
  assert.equal(state.paper.paper_title_display, "π₀.₅");
  reader.render(); // Safe no-op without a DOM container.
  const rows = [];
  const doc = { createElement: () => ({ append(...nodes) { rows.push(nodes.map(node => node.textContent)); } }) };
  reader.mount({ ownerDocument: doc, append() {}, appendChild() {} });
  assert.ok(rows.some(([label, value]) => label === "模型" && value === "gpt-6-2-thinking"));
  let finishOldItem;
  reader.clientProvider = () => ({
    itemWorkspace: key => key === "OLD"
      ? new Promise(resolve => { finishOldItem = resolve; })
      : Promise.resolve({ item_key: key }),
  });
  const oldItem = reader.refresh("OLD");
  assert.ok(!reader.state?.paper, "do not display the preceding paper during selection changes");
  await reader.refresh("NEW");
  finishOldItem({ item_key: "OLD" });
  await oldItem;
  assert.equal(reader.state.item_key, "NEW");

  const fallback = new readerSandbox.PaperFlowReaderIntegration({
    getMainWindow: () => ({ ZoteroPane: { getSelectedItems: () => [selected], selectItem: () => {} } }),
  });
  assert.equal((await fallback.open(selected)).ok, false, "selecting a parent does not open its PDF");

  const control = new controlSandbox.PaperFlowControlCenter(zotero, { reader });
  assert.equal(control.open(), false, "control center must safely no-op without a Zotero DOM");
  // Exercise the actual controls without opening any native windows.
  const elements = [];
  const docMock = {
    head: {appendChild() {}}, body: {appendChild() {}}, getElementById: () => null,
    createElement(tag) {
      const node = {
        tag, dataset: {}, style: {}, classList: {add() {}}, handlers: {},
        append() {}, appendChild() {}, setAttribute(key, value) { this[key] = value; },
        addEventListener(key, handler) { this.handlers[key] = handler; }
      };
      elements.push(node);
      return node;
    }
  };
  let resumes = 0;
  const requested = [];
  let selection = selected;
  const replyWindow = {
    document: docMock, addEventListener(name, listener) { this[name] = listener; },
  };
  const replyControl = new controlSandbox.PaperFlowControlCenter({getMainWindow: () => replyWindow}, {
    reader: { selectedItem: () => selection, refresh: key => requested.push(key) },
    actions: {saveCopiedReply: async () => ({message: "待确认", label: "按回包来源保存",
      resume: async () => { resumes++; return {message: "已保存"}; }})}
  });
  assert.ok(replyControl.open());
  replyControl.root.isConnected = true;
  await new Promise(setImmediate);
  assert.deepEqual(requested, [selected.key]);
  selection = null;
  await replyControl.refresh();
  assert.deepEqual(requested, [selected.key, ""]);
  const saveButton = elements.find(node => node.textContent?.includes("保存已复制"));
  const dismiss = elements.find(node => node.textContent === "取消");
  const status = elements.find(node => node.role === "status");
  assert.ok(dismiss.hidden);
  saveButton.handlers.click();
  await new Promise(setImmediate);
  const accept = elements.find(node => node.textContent === "按回包来源保存");
  assert.ok(saveButton.hidden && !accept.hidden && !dismiss.hidden);
  assert.equal(status.textContent, "待确认");
  replyWindow.keydown({key: "Escape"});
  assert.ok(replyControl.root.hidden);
  assert.ok(replyControl.open());
  await replyControl.showAnalysis({prepare: true});
  assert.match(status.textContent, /待确认的回复/);
  assert.ok(!accept.hidden && !dismiss.hidden);
  accept.handlers.click();
  await new Promise(setImmediate);
  assert.equal(resumes, 1);
  assert.equal(status.textContent, "已保存");
  assert.ok(!saveButton.hidden && accept.hidden && dismiss.hidden);
  const messages = [];
  const readerControl = new controlSandbox.PaperFlowControlCenter({getMainWindow: () => ({document: docMock})}, {
    reader, notify: message => messages.push(message),
  });
  tabs.selectedID = "reader";
  assert.ok(readerControl.open());
  await new Promise(setImmediate);
  assert.equal(reader.itemKey, other.key);
  const openButton = elements.filter(node => node.textContent === "打开 Zotero Reader").at(-1);
  let now = 1000;
  controlSandbox.Date = { now: () => now };
  openButton.handlers.click();
  await new Promise(setImmediate);
  assert.deepEqual(opened, [15, 23, 23, 23]);
  assert.equal(reader.itemKey, other.key);
  tabs.selectedID = "zotero-pane";
  selectionItems = [{ ...selected, getAttachments: () => [] }];
  now += 100;
  openButton.handlers.command();
  await new Promise(setImmediate);
  assert.match(messages.at(-1), /PDF/);
  assert.equal(opened.length, 4);
  selectionItems = [selected];
  zotero.Reader.open = async () => { throw Error("failed"); };
  assert.equal((await reader.open()).ok, false);
  readerControl.close();

  // Run the native panel with a controllable selection and timers.
  let tick, timeout, finishPrepare;
  const win = {
    document: docMock,
    setInterval(cb) { tick = cb; return 1; }, clearInterval() { tick = null; },
    setTimeout(cb) { timeout = cb; return 2; }, clearTimeout() { timeout = null; },
  };
  const statusA = {
    analysis_status: "pending", pdf_ready: true, discussion_count: 3,
    publication_enabled: true, publication_pending: 0,
  };
  const statusB = {
    analysis_status: "complete", pdf_ready: false, discussion_count: 0,
    publication_enabled: false, publication_pending: 1,
  };
  let reads = 0;
  reader.clientProvider = () => ({itemWorkspace: async key => {
    reads++;
    return {linked: true, paper: {paper_uid: key, paper_title: "Paper " + key, paper_arxiv_version: 2},
      reading_status: {...(key === selected.key ? statusA : statusB)}};
  }});
  const prepared = [];
  const panel = new controlSandbox.PaperFlowControlCenter({getMainWindow: () => win}, {
    reader, actions: {
      readerDiscussionStatus: uid => uid === selected.key ? "已收录本篇" : "",
      gptProvider: () => "deepseek-web",
      prepareGptPro: provider => {
        prepared.push(provider);
        return new Promise(resolve => { finishPrepare = resolve; });
      },
    },
  });
  assert.ok(panel.open());
  panel.root.isConnected = true;
  await new Promise(setImmediate);
  assert.equal(panel.activeTab, "analysis");
  const overview = panel._progress;
  assert.equal(overview.pdf.textContent, "v2 已下载");
  assert.equal(overview.analysis.textContent, "仅有追问");
  assert.equal(overview.discussion.textContent, "3 轮");
  assert.equal(overview.automatic.textContent, "已收录本篇");
  assert.match(overview.publication.textContent, /公开发布/);
  assert.doesNotMatch(overview.publication.textContent, /成功/);
  for (let i = 0; i < 6; i++) await tick();
  assert.equal(reads, 1, "idle panel does not continuously reload Core");
  statusA.handoff_prepared = true;
  await panel.refresh();
  assert.equal(overview.analysis.textContent, "已生成提示词");
  Object.assign(statusA, {analysis_status: "running", publication_pending: 2});
  await panel.refresh();
  assert.equal(overview.analysis.textContent, "分析中");
  assert.match(overview.publication.textContent, /2 条待发布/);
  Object.assign(statusA, {analysis_status: "failed", publication_failed: true, publication_pending: 0});
  for (let i = 0; i < 6; i++) await tick();
  assert.equal(overview.analysis.textContent, "分析失败");
  assert.match(overview.publication.textContent, /发布失败/);
  assert.doesNotMatch(overview.publication.textContent, /0 条/);
  Object.assign(statusA, {analysis_status: "complete", publication_failed: false, publication_last_success: true});
  await panel.refresh();
  assert.equal(overview.analysis.textContent, "已完成");
  assert.equal(overview.discussion.textContent, "3 轮");
  assert.match(overview.publication.textContent, /最近一条发布回执成功/);
  panel.replyStatus.textContent = "上篇反馈";
  selectionItems = [other];
  await tick();
  assert.equal(overview.title.textContent, "Paper " + other.key);
  assert.equal(overview.pdf.textContent, "未就绪");
  assert.equal(overview.discussion.textContent, "0 轮");
  assert.equal(overview.automatic.textContent, "");
  assert.equal(panel.replyStatus.textContent, "");
  assert.match(overview.publication.textContent, /已暂停/);
  const select = elements.filter(node => node.tag === "select").at(-1);
  select.value = "gemini-web";
  const direct = panel.showAnalysis({prepare: true});
  panel._hide();
  panel.open();
  await panel.showAnalysis({prepare: true});
  assert.deepEqual(prepared, ["deepseek-web"], "quick action uses the connected service exactly once");
  finishPrepare("提示词已复制，请上传 PDF 后发送。");
  await direct;
  assert.ok(panel.root.hidden && panel._guide && timeout && !tick);
  panel.open();
  await new Promise(setImmediate);
  assert.ok(!panel._guide && !timeout && tick);
  assert.equal(panel.replyStatus.textContent, "", "opening status should not suggest a duplicate submission");
  panel.actions.prepareGptPro = async provider => { prepared.push(provider); throw Error("请重新连接"); };
  select.value = "gemini-web";
  await panel._prepare(false);
  assert.equal(prepared.at(-1), "gemini-web");
  assert.ok(!panel.root.hidden && !select.disabled && !panel._guide);
  assert.match(panel.replyStatus.textContent, /请重新连接/);
  selectionItems = [];
  await tick();
  assert.match(overview.title.textContent, /单选论文/);
  assert.equal(overview.analysis.textContent, "—");
  panel.close();
  assert.ok(!tick && !timeout);
  reader.state = {paper_uid: "legacy", analysis: {status: "analysis-unavailable"}};
  assert.equal(reader.readingSummary().analysis, "分析不可读");
  assert.match(reader.readingSummary().publication, /未知/);
  const namespaces = [];
  const namespaceDoc = {
    createElementNS: (namespace, tag) => {
      namespaces.push({ namespace, tag });
      return { namespace, tag };
    },
  };
  assert.equal(control._html(namespaceDoc, "aside").namespace, "http://www.w3.org/1999/xhtml");
  assert.equal(reader._html(namespaceDoc, "div").namespace, "http://www.w3.org/1999/xhtml");
  assert.deepEqual(namespaces.map((entry) => entry.tag), ["aside", "div"]);
  control.close();
  const protectedFailure = new controlSandbox.PaperFlowControlCenter(zotero, {
    clientProvider: () => ({
      health: async () => ({ ok: true }),
      jobs: async () => { throw new Error("Core HTTP 401"); },
    }),
  });
  protectedFailure.root = { dataset: {} };
  protectedFailure.coreBadge = { textContent: "" };
  protectedFailure.jobStatus = { textContent: "" };
  await protectedFailure.refresh();
  assert.equal(protectedFailure.root.dataset.core, "offline");
  assert.equal(protectedFailure.coreBadge.textContent, "Core 连接异常");
  assert.equal(protectedFailure.jobStatus.textContent, "Core HTTP 401");
  let finishHealth;
  let staleJobReads = 0;
  const closing = new controlSandbox.PaperFlowControlCenter(zotero, {
    clientProvider: () => ({
      health: () => new Promise(resolve => { finishHealth = resolve; }),
      jobs: () => { staleJobReads++; return { jobs: [] }; },
    }),
  });
  closing.root = { dataset: {} };
  const pendingRefresh = closing.refresh();
  closing.close();
  finishHealth({ ok: true });
  await pendingRefresh;
  closing.root = { dataset: {} };
  const stale = closing.refresh();
  closing.clientProvider = () => null;
  await closing.refresh();
  finishHealth({ ok: true });
  await stale;
  assert.equal(closing.root.dataset.core, "offline");
  assert.equal(staleJobReads, 0);
  const source = fs.readFileSync(path.resolve(__dirname, "../../integrations/zotero-paperflow/src/control-center.js"), "utf8");
  for (const label of ["收件箱", "分析", "阅读", "订阅", "社区", "更多", "从 Core 导入论文", "订阅 Inbox", "社区与标注", "诊断与设置", "当前阅读工作区", "Research Operations", "Core 已连接", "aria-selected"]) assert.ok(source.includes(label));
  console.log("PaperFlow Zotero Reader/control-center tests passed");
}

main().catch((error) => { console.error(error); process.exitCode = 1; });
