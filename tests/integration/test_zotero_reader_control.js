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
  const selected = { key: "ITEM0001", id: 11, isAttachment: () => false, isNote: () => false };
  const zotero = {
    Reader: { open: async () => {} },
    getMainWindow: () => ({ ZoteroPane: { getSelectedItems: () => [selected], selectItem: () => {} } }),
  };
  const reader = new readerSandbox.PaperFlowReaderIntegration(zotero, {
    clientProvider: () => ({
      itemWorkspace: async () => ({ ok: true, item_key: "ITEM0001", paper: { paper_uid: "arxiv:2504.16054", paper_title_display: "π₀.₅" }, analysis: { status: "complete", provider: "chatgpt-web", model: "gpt-6-2-thinking" } }),
    }),
  });
  assert.equal(JSON.stringify(reader.capabilities()), JSON.stringify({ publicReader: true, itemSelection: true, itemPane: false }));
  assert.equal(reader.selectedItem(), selected);
  assert.equal(JSON.stringify(await reader.open(selected)), JSON.stringify({ ok: true, mode: "reader" }));
  const state = await reader.refresh("ITEM0001");
  assert.equal(state.paper.paper_title_display, "π₀.₅");
  reader.render(); // Safe no-op without a DOM container.
  const rows = [];
  const doc = { createElement: () => ({ append(...nodes) { rows.push(nodes.map(node => node.textContent)); } }) };
  reader.mount({ ownerDocument: doc, append() {}, appendChild() {} });
  assert.ok(rows.some(([label, value]) => label === "模型" && value === "gpt-6-2-thinking"));

  const fallback = new readerSandbox.PaperFlowReaderIntegration({
    getMainWindow: () => ({ ZoteroPane: { getSelectedItems: () => [selected], selectItem: () => {} } }),
  });
  assert.equal(JSON.stringify(await fallback.open(selected)), JSON.stringify({ ok: true, mode: "selection" }));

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
  const replyControl = new controlSandbox.PaperFlowControlCenter({getMainWindow: () => ({document: docMock})}, {
    actions: {saveCopiedReply: async () => ({message: "待确认", label: "按回包来源保存",
      resume: async () => { resumes++; return {message: "已保存"}; }})}
  });
  assert.ok(replyControl.open());
  const saveButton = elements.find(node => node.textContent?.includes("保存已复制"));
  const dismiss = elements.find(node => node.textContent === "取消");
  const status = elements.find(node => node.role === "status");
  assert.ok(dismiss.hidden);
  saveButton.handlers.click();
  await new Promise(setImmediate);
  const accept = elements.find(node => node.textContent === "按回包来源保存");
  assert.ok(saveButton.hidden && !accept.hidden && !dismiss.hidden);
  assert.equal(status.textContent, "待确认");
  accept.handlers.click();
  await new Promise(setImmediate);
  assert.equal(resumes, 1);
  assert.equal(status.textContent, "已保存");
  assert.ok(!saveButton.hidden && accept.hidden && dismiss.hidden);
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
  const closing = new controlSandbox.PaperFlowControlCenter(zotero, {
    clientProvider: () => ({ health: () => new Promise(resolve => { finishHealth = resolve; }) }),
  });
  closing.root = { dataset: {} };
  const pendingRefresh = closing.refresh();
  closing.close();
  finishHealth({ ok: true });
  await pendingRefresh;
  const source = fs.readFileSync(path.resolve(__dirname, "../../integrations/zotero-paperflow/src/control-center.js"), "utf8");
  for (const label of ["收件箱", "分析", "阅读", "订阅", "社区", "更多", "从 Core 导入论文", "订阅 Inbox", "社区与标注", "诊断与设置", "当前阅读工作区", "Research Operations", "Core 已连接", "aria-selected"]) assert.ok(source.includes(label));
  console.log("PaperFlow Zotero Reader/control-center tests passed");
}

main().catch((error) => { console.error(error); process.exitCode = 1; });
