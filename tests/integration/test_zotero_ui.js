"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const source = fs.readFileSync(
  path.resolve(__dirname, "../../integrations/zotero-paperflow/src/ui.js"),
  "utf8"
);
const sandbox = { console, setTimeout, clearTimeout };
vm.runInNewContext(source, sandbox, { filename: "ui.js" });
const Ui = sandbox.PaperFlowZoteroUi;

const columns = [];
const sections = [];
const insertedFTL = [];
let observer;
const published = [];
let controlCenterOpened = 0;
const fakeZotero = {
  ItemTreeManager: {
    registerColumn: (column) => columns.push(column),
    unregisterColumn: () => {},
    refresh: () => {},
  },
  ItemPaneManager: {
    registerSection: (section) => sections.push(section),
    unregisterSection: () => {},
  },
  getMainWindow: () => ({
    MozXULElement: {
      insertFTLIfNeeded: (name) => insertedFTL.push(name),
    },
  }),
  Notifier: {
    registerObserver: (value) => { observer = value; return 7; },
    unregisterObserver: () => {},
  },
  debug: () => {},
};

async function main() {
  const prepared = [];
  const ui = new Ui(fakeZotero, {
    rootURI: "resource://paperflow/",
    openControlCenter: () => { controlCenterOpened += 1; },
    prepareReading: item => prepared.push(item.id),
    debounceMs: 10,
    statusProvider: async () => ({ ai: "已完成", reading: "未读", sync: "正常" }),
    eventPublisher: async (key, options) => published.push({ key, options }),
  });
  const htmlNode = ui._html({
    createElementNS: (namespace, tag) => ({ namespace, tag }),
  }, "section");
  assert.equal(htmlNode.namespace, "http://www.w3.org/1999/xhtml");
  assert.equal(htmlNode.tag, "section");
  assert.equal(typeof ui.openControlCenter, "function");
  ui.openControlCenter();
  assert.equal(controlCenterOpened, 1);
  ui.start();
  assert.equal(columns.length, 6);
  assert.deepEqual(Array.from(columns[0].enabledTreeIDs), ["main"]);
  assert.equal(columns[0].pluginID, "paperflow-zotero@threeyang");
  assert.equal(insertedFTL[0], "paperflow.ftl");
  assert.equal(sections.length, 1);
  assert.equal(sections[0].pluginID, "paperflow-zotero@threeyang");
  assert.equal(sections[0].header.l10nID, "paperflow-item-pane-header");
  assert.equal(sections[0].header.icon, "resource://paperflow/icons/paperflow.svg");
  assert.equal(sections[0].sidenav.l10nID, "paperflow-item-pane-header");
  assert.equal(columns[0].dataProvider({ key: "A" }), "—");
  observer.notify("modify", "item", ["A"]);
  await new Promise((resolve) => setTimeout(resolve, 1100));
  assert.equal(columns[0].dataProvider({ key: "A" }), "已完成");
  assert.equal(published.length, 1);
  assert.equal(published[0].key, "A");
  fakeZotero.Items = { get: id => Number(id) === 42 ? { parentID: 41 } : { key: "PARENT" } };
  observer.notify("add", "collection-item", ["3-41"]);
  observer.notify("add", "item", [42]);
  await new Promise(resolve => setTimeout(resolve, 350));
  assert.deepEqual(published.map(event => event.key), ["A", "41"]);
  assert.equal(columns[0].dataProvider({ key: "PARENT" }), "已完成");
  ui.statusProvider = async () => ({
    linked: true, mapping: { status: "complete", ai: "旧状态", analysis_model: "old-model" },
    analysis_status: "complete", analysis_provider: "chatgpt-web", analysis_model: "gpt-6-2-thinking"
  });
  await ui.refreshItem("B");
  assert.equal(columns[0].dataProvider({ key: "B" }), "已完成");
  assert.equal(ui._value("B", "analysis_model"), "gpt-6-2-thinking");
  assert.equal(ui._value("B", "analysis_provider"), "chatgpt-web");
  ui.statusProvider = async () => ({ linked: true, mapping: { status: "complete" }, analysis_status: "not-analyzed" });
  await ui.refreshItem("B");
  assert.equal(columns[0].dataProvider({ key: "B" }), "待分析");

  let finishStatus;
  ui.statusProvider = () => new Promise(resolve => { finishStatus = resolve; });
  const slowStatus = ui.refreshItem("B");
  ui.statusProvider = async () => ({ analysis_status: "complete" });
  await ui.refreshItem("B");
  finishStatus({ analysis_status: "failed" });
  await slowStatus;
  assert.equal(columns[0].dataProvider({ key: "B" }), "已完成");

  let finishAnnotations;
  ui.statusProvider = async () => ({ paper_uid: "old" });
  ui.annotationProvider = () => new Promise(resolve => { finishAnnotations = resolve; });
  const slowAnnotations = ui.refreshItem("C");
  await new Promise(setImmediate);
  ui.statusProvider = async () => ({ paper_uid: "new" });
  ui.annotationProvider = async () => ({ count: 3 });
  await ui.refreshItem("C");
  finishAnnotations({ count: 17 });
  await slowAnnotations;
  assert.equal(ui._value("C", "annotation_count"), 3);

  function paneButtons(item) {
    const buttons = [];
    const ownerDocument = { getElementById: () => true, createElement(tag) {
      const element = { append() {}, appendChild() {}, addEventListener(type, fn) { this[type] = fn; } };
      if (tag === "button") buttons.push(element);
      return element;
    } };
    ui.renderPane({ ownerDocument, appendChild() {} }, item);
    return buttons;
  }
  const itemButtons = paneButtons({ id: 5, isRegularItem: () => true });
  assert.deepEqual(itemButtons.map(button => button.textContent), ["准备 GPT Pro 精读", "打开控制中心"]);
  itemButtons[0].click();
  itemButtons[1].click();
  assert.equal(controlCenterOpened, 2);
  paneButtons({ id: 6, isPDFAttachment: () => true })[0].click();
  assert.deepEqual(prepared, [5, 6]);
  assert.equal(paneButtons({ id: 7, isNote: () => true }).length, 1);
  assert.equal(paneButtons({ id: 8, deleted: true, isRegularItem: () => true }).length, 1);

  const firstPane = {}, secondPane = {};
  const renders = [];
  ui.renderPane = (body, item) => renders.push([body, item?.key]);
  sections[0].onRender({ body: firstPane, item: { key: "A" } });
  sections[0].onRender({ body: secondPane, item: { key: "B" } });
  await new Promise(setImmediate);
  assert.deepEqual(renders, [[firstPane, "A"], [secondPane, "B"], [firstPane, "A"], [secondPane, "B"]]);
  sections[0].onRender({ body: firstPane, item: { key: "A" } });
  sections[0].onRender({ body: firstPane, item: null });
  await new Promise(setImmediate);
  assert.equal(renders.at(-1)[1], undefined);
  ui.stop();
  console.log("PaperFlow Zotero UI adapter tests passed");
}

main().catch((error) => { console.error(error); process.exitCode = 1; });
