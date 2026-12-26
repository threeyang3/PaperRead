"use strict";

// No clients, accounts or network. Use real Reader routing, queue storage,
// UI adapter and workflow with a simulated mounted Zotero document.
const assert = require("node:assert/strict");
const { webcrypto } = require("node:crypto");
const { PaperFlowReadingWorkflow: Workflow } = require("../../integrations/zotero-paperflow/src/reading-workflow.js");
const { PaperFlowReadingQueue: Queue } = require("../../integrations/zotero-paperflow/src/reading-queue.js");
const { PaperFlowGptReader: Adapter } = require("../../integrations/zotero-paperflow/src/gpt-reader.js");
const { PaperFlowReaderThreads: Threads } = require("../../integrations/zotero-paperflow/src/reader-threads.js");
const { PaperFlowMacReaderRouter: Router } = require("../../integrations/zotero-paperflow/src/mac-reader-router.js");
const uid = "arxiv:2606.00123", sha256 = "a".repeat(64), provider = "chatgpt-web";
const prompt = "# ReadPaper web exchange instructions v7\n\nFixed envelope fields:\n" +
  JSON.stringify({ protocol: "paperflow.web-analysis.v1", producer: "gpt-pro", paper_uid: uid,
    source_version: 1, pdf_sha256: sha256, provider }, null, 2) + "\n\nPaper metadata:\n{}";
const target = { uid, itemKey: "ABCD1234", itemID: 41, libraryID: 1, provider, confirmed: true };
const url = "https://chatgpt.com/c/00000000-0000-0000-0000-000000000001";
const scope = "library:1:attachment:FILE0001";

function fixture(storage = {}) {
  const timers = new Map();
  let sequence = 0;
  const item = { id: 41, key: target.itemKey, libraryID: 1, getAttachments: () => [42], isRegularItem: () => true };
  const file = { id: 42, key: "FILE0001", parentItem: item, libraryID: 1, isPDFAttachment: () => true };
  const state = { ok: true, linked: true, paper_uid: uid, item_key: item.key,
    mapping: { zotero: { item_key: item.key, library_id: "1" } },
    paper: { system_content_hash: sha256, paper_arxiv_version: 1 },
    reading_status: { pdf_ready: true, analysis_status: "pending" } };
  const saved = () => {
    Object.assign(state.paper, { web_result_sha256: "b".repeat(64), ai_analysis_publisher: "gpt-pro",
      ai_analysis_provider: provider });
    Object.assign(state.reading_status, { analysis_status: "complete",
      review: { page_count: 2, issues: [{ page: 2 }] } });
  };
  const log = [], errors = [];
  const node = { checkVisibility: () => true, getAttribute() { return null; } };
  const input = { ...node, localName: "textarea", value: "", hint: "提出问题，AI 将根据 PDF 全文回答",
    getAttribute(name) { return name === "placeholder" ? this.hint : ""; },
    dispatchEvent(event) { assert.equal(event.type, "input"); this.onInput?.(); } };
  let pending, submitted, receipt;
  const button = { ...node, title: "发送", matches: selector => selector.startsWith(".send-button"),
    click() {
      const status = JSON.parse(storage.queue).jobs[0].status;
      submitted = input.value;
      log.push({ status, submitted });
      input.value = "";
      receipt = { answered: true, url, model: "ChatGPT" };
    } };
  const root = { ...node, querySelectorAll(selector) {
    if (selector.startsWith("textarea")) return [input];
    if (selector.startsWith(".send-button")) return [button];
    return [];
  } };
  const panel = { ...node, querySelectorAll: selector => selector === "#input-area-container" ? [root] : [] };
  const win = { crypto: webcrypto, Event, Zotero_Tabs: { selectedID: "reader" },
    Meet: { Connector: { AI: "ChatGPT", url, time: Date.now() / 1000 } },
    document: { querySelectorAll: () => [panel], getElementById: () => null },
    setTimeout(fn, delay) {
      timers.set(++sequence, { fn, delay });
      return sequence;
    },
    clearTimeout(id) { timers.delete(id); } };
  // Adapter rendering delay is independent from the persistent task timer.
  class TestAdapter extends Adapter { async delay() {} }
  const router = new Router({
    enabled: () => true, browserMode: () => true,
    paper: async () => ({ uid, scope }), threads: new Threads(async () => uid),
    history: async fn => fn({ execute: async (_, args) => {
      if (args?.scope) return receipt && args.question === submitted ? [{ getResultByName: k => receipt[k] }] : [];
      return [];
    } }),
    pending: () => pending, setPending: value => { pending = value; },
    bindings: () => ({ [uid]: url }), setBindings() {},
    edge: async (action, source, dest) => {
      if (action === "inspect") return { url, href: win.Meet.Connector.url };
      assert.equal(action, "prepare");
      win.Meet.Connector.url = dest;
      return { tab: "12" };
    },
    delay: async () => { throw Error("unexpected wait"); },
  });
  const client = { itemWorkspace: async () => state, aiMarkdown: async () => ({ content: "精读", filename: "AI.md" }) };
  const api = {
    currentReplyContext: async () => ({ win, item, attachment: file }),
    getItemById: async id => id === 42 ? file : item,
    paperUid: () => uid, explicitPaperVersion: () => null, readerPaper: async () => ({ parent: item, attachment: file }),
    paperSnapshot: async () => ({ paper_uid: uid, paper_arxiv_version: 1 }),
    pdfAttachment: async () => ({ id: 42, key: file.key, sha256 }),
  };
  const flow = new Workflow({
    win, client, Queue, Adapter: TestAdapter, api, router, libraryID: 1, valid: () => true, ready: () => true,
    read: k => storage[k] || "", write(k, v) { storage[k] = v; }, refresh() {},
    reader: id => id === "reader" ? { itemID: 42 } : null, getWindow: () => win,
    report: error => errors.push(error), archiveWrite: () => false,
    stage: async () => ({ snapshot: { paper_uid: uid }, sha256, attachmentID: 42, sourceVersion: 1 }),
    prepare: async () => prompt, project: async job => log.push({ project: job.itemKey }),
    openPdf: async (id, location) => log.push({ id, location }),
  });
  const run = async (delay = 100) => {
    await Promise.resolve();
    for (const [id, task] of timers) {
      if (task.delay !== delay) continue;
      timers.delete(id);
      await task.fn();
      return;
    }
    assert.fail("missing timer " + delay);
  };
  return { flow, input, panel, item, file, win, api, saved, state, run, router, log, timers, errors,
    job: () => flow.snapshot().jobs[0] };
}

async function main() {
  const storage = {};
  const f = fixture(storage);
  const { flow, run, log, job } = f;
  assert.equal(flow.mode(), "off");
  flow.notify("select", "tab", ["reader"]);
  flow.notify("add", "item", [41]);
  assert.equal(f.timers.size, 0);
  assert.throws(() => flow.setMode({ mode: "favorite", provider }), /确认/);
  await assert.rejects(flow.start({ ...target, confirmed: false }), /确认/);
  await assert.rejects(flow.start({ ...target, provider: "gemini-web" }), /确认/);
  await assert.rejects(flow.start({ ...target, itemKey: "OTHER001" }), /切换/);
  await flow.start(target);
  await flow.start(target);
  await run();
  assert.deepEqual(log, [{ status: "waiting", submitted: prompt }]);
  assert.equal(job().status, "waiting");
  assert.ok(!storage.queue.includes("ReadPaper"));
  await flow.saved({ paper_uid: uid, provider, pdf_sha256: sha256, source_version: 1 }, job().sentAt - 1);
  assert.equal(job().status, "waiting");
  flow.close();
  const resumed = fixture(storage);
  resumed.saved();
  await resumed.run(4000);
  assert.equal(resumed.job().status, "done");
  assert.deepEqual(resumed.log, [{ project: target.itemKey }]);
  assert.equal((await resumed.flow.view(target)).content, "精读");
  await assert.rejects(resumed.flow.navigate({ ...target, page: 1 }, true), /页码/);
  await resumed.flow.navigate({ ...target, page: 2 }, true);
  assert.deepEqual(resumed.log.at(-1), { id: 42, location: { pageIndex: 1 } });
  resumed.state.reading_status.review.supplements = [{ page: 1, kind: "figure" }, { page: 11 }];
  await resumed.flow.navigate({ ...target, page: 1 }, true);
  assert.deepEqual(resumed.log.at(-1), { id: 42, location: { pageIndex: 0 } });
  await assert.rejects(resumed.flow.navigate({ ...target, page: 11 }, true), /页码/);
  resumed.state.reading_status.review.supplements = [];
  resumed.state.reading_status.review.coverage = [{ pages: [1] }];
  await resumed.flow.navigate({ ...target, page: 1 }, true);
  assert.deepEqual(resumed.log.at(-1), { id: 42, location: { pageIndex: 0 } });
  await resumed.flow.navigate(target);
  assert.equal(resumed.log.length, 4);
  await resumed.flow.start({ ...target, reanalyze: true });
  await resumed.run();
  assert.equal(resumed.job().status, "waiting");
  await resumed.run(4000);
  assert.equal(resumed.job().status, "waiting", "baseline cannot count as a new answer");
  await resumed.flow.saved({ paper_uid: uid, provider, pdf_sha256: sha256, source_version: 2 }, resumed.job().sentAt + 1);
  assert.equal(resumed.job().status, "waiting");
  await resumed.flow.saved({ paper_uid: uid, provider, pdf_sha256: sha256, source_version: 1 }, resumed.job().sentAt + 1);
  assert.equal(resumed.job().status, "done");

  const second = fixture();
  second.input.hint = "Ask a question and AI will answer using the full PDF";
  second.state.paper.paper_arxiv_version = 2;
  const stage = second.flow.stage;
  second.flow.stage = async () => ({ ...await stage(), sourceVersion: 2 });
  second.flow.prepare = async () => prompt.replace('"source_version": 1', '"source_version": 2');
  await assert.rejects(second.flow.start({ ...target, attachmentID: 43 }), /切换/);
  await second.flow.start(target);
  await second.run();
  assert.equal(second.job().status, "waiting");
  assert.equal(second.job().sourceVersion, 2);

  const stale = fixture();
  await stale.flow.start(target);
  stale.api.explicitPaperVersion = () => 2;
  await stale.run();
  assert.equal(stale.job().status, "failed");
  assert.deepEqual(stale.log, []);

  for (const [setup, reason, expected = ""] of [
    [f => { f.input.value = "用户草稿"; }, /草稿/, "用户草稿"],
    [f => { f.input.hint = "聊天"; }, /全文/],
    [f => { f.input.message = { file: "private.pdf" }; }, /草稿/],
    [f => { f.state.paper.system_content_hash = "c".repeat(64); }, /版本/],
    [f => { f.state.mapping.zotero.library_id = "2"; }, /关联/],
    [f => { f.input.onInput = () => { f.input.value = "修改后"; }; }, /草稿/, "修改后"],
    [f => { f.router.paper = async () => ({ uid, scope: "library:2:attachment:OTHER001" }); }, /关联/],
    [f => { f.flow.prepare = async () => "unknown"; }, /手动/],
    [f => { f.flow.prepare = async () => prompt.replace(uid, "doi:another"); }, /版本/],
  ]) {
    const blocked = fixture();
    await blocked.flow.start(target);
    setup(blocked);
    await blocked.run();
    assert.deepEqual(blocked.log, []);
    assert.equal(blocked.job().status, "failed");
    assert.match(blocked.job().reason, reason);
    assert.equal(blocked.input.value, expected);
  }
  for (const [mode, event, type, ids] of [["first-open", "select", "tab", ["reader"]], ["favorite", "add", "item", [42]]]) {
    const automatic = fixture();
    automatic.flow.setMode({ mode, provider, confirmed: true });
    assert.equal(automatic.timers.size, 0);
    automatic.flow.notify(event, type, ids);
    await automatic.run(1500);
    assert.equal(automatic.job().status, "queued");
    automatic.flow.setMode({ mode: "off" });
    assert.equal(automatic.job().status, "cancelled");
    await automatic.run();
    assert.deepEqual(automatic.log, []);
    const existing = fixture();
    existing.saved();
    existing.flow.setMode({ mode, provider, confirmed: true });
    existing.flow.notify(event, type, ids);
    await existing.run(1500);
    await existing.run();
    assert.equal(existing.job().status, "done");
    assert.deepEqual(existing.log, []);
  }
  const other = fixture();
  other.flow.setMode({ mode: "favorite", provider, confirmed: true });
  other.item.libraryID = 12;
  other.flow.notify("add", "item", [42]);
  await other.run(1500);
  assert.equal(other.job(), undefined);
  const added = fixture();
  added.flow.setMode({ mode: "favorite", provider, confirmed: true });
  added.flow.notify("add", "item", [42]);
  await added.run(1500);
  added.item.getAttachments = () => [42, 43];
  added.api.getItemById = async id => ({ ...added.file, id });
  await added.run();
  assert.equal(added.job().status, "failed", "a second attachment makes auto-send ambiguous");
  assert.deepEqual(added.log, []);
  await waitingForFile();
  await returningToPaper();
  await revokedMode();
  await manualReceipt();
  await manualAfterTabClosed();
  await versionConversations();
  console.log("PaperFlow Zotero full-reading workflow tests passed");
}

async function waitingForFile() {
  const storage = {}, f = fixture(storage);
  f.flow.setMode({ mode: "favorite", provider, confirmed: true });
  f.api.pdfAttachment = async () => null;
  f.flow.notify("modify", "item", [42]);
  await new Promise(setImmediate);
  assert.equal(f.timers.size, 0, "a modification alone cannot authorize a paper");
  f.flow.notify("add", "item", [42]);
  await f.run(1500);
  assert.equal(f.job().status, "downloading");
  assert.equal(f.job().step, 1);
  assert.equal(f.job().sha256, "");
  assert.equal(f.log.length, 0);
  f.flow.close();
  const g = fixture(storage);
  const ready = g.api.pdfAttachment;
  g.api.pdfAttachment = async () => { throw Object.assign(Error(), { name: "NotFoundError" }); };
  g.flow.notify("modify", "item", [41]);
  await new Promise(setImmediate);
  assert.equal(g.job().nextAt, f.job().nextAt);
  g.flow.notify("modify", "item", [42]);
  await new Promise(setImmediate);
  await g.run();
  assert.equal(g.job().status, "downloading");
  assert.ok(g.job().attempts > 0);
  g.api.pdfAttachment = ready;
  g.flow.notify("modify", "item", [42, 42]);
  await new Promise(setImmediate);
  await g.run();
  assert.equal(g.job().status, "queued");
  assert.equal(g.job().id, f.job().id);
  assert.equal(g.job().sha256, sha256);
  await g.run();
  assert.equal(g.log.length, 1);
  assert.equal(g.job().status, "waiting");
  assert.equal(g.flow.snapshot().jobs.length, 1);
  assert.equal(g.job().step, 3);
  const cancelled = fixture();
  cancelled.flow.setMode({ mode: "favorite", provider, confirmed: true });
  cancelled.api.pdfAttachment = async () => null;
  cancelled.flow.notify("add", "item", [42]);
  await cancelled.run(1500);
  cancelled.flow.setMode({ mode: "off" });
  cancelled.flow.notify("modify", "item", [42]);
  assert.equal(cancelled.job().status, "cancelled");
  assert.deepEqual(cancelled.log, []);
}

async function returningToPaper() {
  for (const origin of ["manual", "open"]) {
    const storage = {}, f = fixture(storage);
    if (origin === "manual") {
      await f.flow.start(target);
      f.input.onInput = () => { f.win.Zotero_Tabs.selectedID = "other"; };
    } else {
      f.flow.setMode({ mode: "first-open", provider, confirmed: true });
      f.flow.notify("select", "tab", ["reader"]);
      await f.run(1500);
      f.win.Zotero_Tabs.selectedID = "other";
    }
    await f.run();
    assert.equal(f.job().status, "returning");
    assert.equal(f.input.value, "");
    assert.equal(f.log.length, 0);
    f.flow.close();
    const g = fixture(storage);
    const steps = new Set();
    g.flow.refresh = () => steps.add(g.job().step);
    g.win.Zotero_Tabs.selectedID = "other";
    g.flow.notify("select", "tab", ["other"]);
    await g.run(1500);
    assert.equal(g.job().status, "returning");
    g.win.Zotero_Tabs.selectedID = "reader";
    g.flow.notify("select", "tab", ["reader"]);
    await g.run(1500);
    assert.equal(g.job().status, "queued");
    await g.run();
    assert.deepEqual(g.log, [{ status: "waiting", submitted: prompt }]);
    assert.ok(steps.has(1) && steps.has(2) && steps.has(3));
    g.flow.notify("select", "tab", ["reader"]);
    if (origin === "open") await g.run(1500);
    assert.equal(g.job().status, "waiting");
    assert.equal(g.log.length, 1, "returning never repeats an attempted send");
  }
  const f = fixture();
  await f.flow.start(target);
  f.win.Zotero_Tabs.selectedID = "other";
  await f.run();
  assert.equal(f.job().status, "returning");
  f.win.Zotero_Tabs.selectedID = "reader";
  f.api.pdfAttachment = async () => ({ id: 42, key: f.file.key, sha256: "f".repeat(64) });
  f.flow.notify("select", "tab", ["reader"]);
  await f.run(1500);
  await f.run();
  assert.equal(f.job().status, "failed");
  assert.match(f.job().reason, /版本/);
  assert.deepEqual(f.log, []);
}

async function revokedMode() {
  for (const explicit of [false, true]) {
    const f = fixture();
    f.flow.setMode({ mode: "favorite", provider, confirmed: true });
    f.flow.notify("add", "item", [42]);
    await f.run(1500);
    const id = f.job().id;
    if (explicit) f.flow.manage({ action: "cancel", id });
    f.flow.setMode({ mode: "off" });
    f.flow.setMode({ mode: "first-open", provider, confirmed: true });
    assert.equal(f.job().status, "cancelled");
    f.flow.notify("select", "tab", ["reader"]);
    await f.run(1500);
    assert.equal(f.job().status, explicit ? "cancelled" : "queued");
    await f.run();
    assert.equal(f.log.length, explicit ? 0 : 1);
    if (!explicit) assert.notEqual(f.job().id, id, "new opt-in must create a distinct job");
  }
  const delayed = fixture();
  let release;
  delayed.flow.setMode({ mode: "favorite", provider, confirmed: true });
  delayed.api.pdfAttachment = () => new Promise(resolve => { release = resolve; });
  delayed.flow.notify("add", "item", [42]);
  const pending = delayed.run(1500);
  await new Promise(setImmediate);
  delayed.flow.setMode({ mode: "off" });
  delayed.flow.setMode({ mode: "favorite", provider, confirmed: true });
  release({ id: 42, key: delayed.file.key, sha256 });
  await pending;
  assert.equal(delayed.job(), undefined, "switching modes invalidates old asynchronous triggers");
}

async function manualReceipt() {
  const f = fixture();
  await f.flow.start(target);
  await f.run();
  f.flow.queue.reviewAfterMs = 0;
  await f.run(4000);
  assert.equal(f.job().status, "review");
  f.flow.queue.enqueue({ ...f.job(), uid: "arxiv:2606.00234", itemKey: "ABCD5678", attachmentKey: "FILE0002" });
  assert.equal(await f.flow.queue.tick(), false);
  const receipt = { paper_uid: uid, provider, producer: "gpt-pro", analysis_reused: false,
    source_version: 1, pdf_sha256: sha256, web_result_sha256: "b".repeat(64) };
  const finish = f.flow.beginArchive(uid);
  assert.equal(f.job().step, 4);
  assert.equal(await f.flow.manualSaved(receipt), false, "a receipt alone cannot confirm the result");
  f.saved();
  for (const mismatch of [{ paper_uid: "other" }, { source_version: 2 }, { producer: "other" },
    { provider: "gemini-web" }, { pdf_sha256: "c".repeat(64) }, { web_result_sha256: "d".repeat(64) }]) {
    assert.equal(await f.flow.manualSaved({ ...receipt, ...mismatch }), false);
  }
  assert.equal(f.job().status, "review");
  assert.equal(await f.flow.manualSaved(receipt), true);
  finish();
  assert.equal(f.job().status, "done");
  assert.equal(await f.flow.manualSaved(receipt), false);
  assert.deepEqual(f.log, [{ status: "waiting", submitted: prompt }, { project: target.itemKey }]);
  let next;
  f.flow.queue.dispatch = async job => { next = job.uid; return "done"; };
  await f.run();
  assert.equal(next, "arxiv:2606.00234");

  const race = fixture();
  await race.flow.start(target);
  await race.run();
  race.saved();
  const results = await Promise.all([race.flow.manualSaved(receipt), race.flow.saved(receipt, race.job().sentAt + 1),
    race.flow.reconcile(race.job())]);
  assert.ok(results.includes(true));
  assert.equal(race.log.filter(e => e.project).length, 1, "only one path may project the same reply");
  const switched = fixture();
  await switched.flow.start(target);
  await switched.run();
  switched.saved();
  switched.flow.client.itemWorkspace = async () => {
    switched.flow.valid = () => false;
    return switched.state;
  };
  await assert.rejects(switched.flow.manualSaved(receipt), /映射/);
  assert.equal(switched.job().status, "waiting");
  assert.equal(switched.log.length, 1);
}

const v1 = { uid, scope, sha256, sourceVersion: 1, libraryID: 1, vaultKey: "c".repeat(64) };
const v2 = { ...v1, sourceVersion: 2, sha256: "d".repeat(64), scope: "library:1:attachment:FILE0002" };
const home = "https://chatgpt.com/";

async function manualAfterTabClosed() {
  const receipt = { paper_uid: uid, provider, producer: "gpt-pro", analysis_reused: false,
    source_version: 1, pdf_sha256: sha256, web_result_sha256: "b".repeat(64) };
  for (const duringInspection of [false, true]) {
    const f = fixture();
    f.router.paper = async () => v1;
    f.flow.vaultKey = async () => v1.vaultKey;
    let recover = false, release, started, inspections = 0;
    const inspection = new Promise(resolve => { started = resolve; });
    f.router.edge = async (action, _, destination) => {
      if (action === "prepare") {
        f.win.Meet.Connector.url = destination;
        return { tab: "test-tab" };
      }
      if (action === "inspect") {
        inspections++;
        if (!f.log.length || recover) return { url: home, href: f.win.Meet.Connector.url };
        if (duringInspection) return new Promise(resolve => { release = resolve; started(); });
        throw Error("simulated closed tab");
      }
      assert.fail(action);
    };
    await f.flow.start(target);
    const running = f.run();
    if (duringInspection) await Promise.race([running, inspection]);
    else {
      await running;
      await f.run(4000);
      assert.equal(f.job().status, "review");
    }
    const request = f.router.pendingFor(uid, v1);
    assert.ok(request?.questionHash);
    assert.equal(request.jobId, f.job().id);
    assert.ok(!JSON.stringify(request).includes("Fixed envelope"));
    assert.equal(f.router.releaseReading({ ...f.job(), id: f.job().id + 1 }, v1.vaultKey), false);
    assert.equal(f.router.releaseReading(f.job(), "other-vault"), false);
    assert.equal(f.router.releaseReading({ ...f.job(), attachmentKey: "FILE0002" }, v1.vaultKey), false);
    assert.equal(await f.flow.manualSaved(receipt), false);
    assert.equal(f.router.status(f.win, v1).pending, true);
    await assert.rejects(f.router.setConversation(v1, "reset"), /尚未确认/);
    f.saved();
    assert.equal(await f.flow.manualSaved(receipt), true);
    if (release) release({ url });
    await running;
    assert.equal(f.job().status, "done");
    assert.equal(f.router.pendingFor(uid, v1), null, "a stale inspection must not revive an archived request");
    const last = inspections;
    recover = true;
    await f.flow.navigate(target);
    assert.equal(inspections, last + 1, "resuming cannot require a stale tab");
    assert.equal(f.log.filter(entry => entry.submitted).length, 1);
    const question = { uid, scope, question: "an unrelated follow-up", since: f.job().sentAt };
    f.router.savePending(question);
    assert.equal(f.router.releaseReading(f.job(), v1.vaultKey), false);
    assert.equal(f.router.pendingFor(uid), question);
  }
}

async function versionConversations() {
  const f = fixture();
  const { router, win } = f;
  let current = v1, selected = url, bindings = { [uid]: url }, visits = [], serial = 1;
  const thread = () => home + "c/00000000-0000-0000-0000-" + String(++serial).padStart(12, "0");
  router.bindings = () => bindings;
  router.setBindings = next => { bindings = next; };
  router.paper = async () => current;
  router.history = async fn => fn({ execute: async (_, args) => {
    if (!args.scope) return [];
    const answer = { scope: current.scope, answered: true, model: "ChatGPT", url: selected };
    return [{ getResultByName: key => answer[key] }];
  } });
  router.edge = async (action, source, destination) => {
    if (action === "inspect") return { url: selected, href: win.Meet.Connector.url };
    assert.equal(action, "prepare");
    win.Meet.Connector.url = destination;
    selected = destination.split("#")[0];
    visits.push(selected);
    return { tab: "test-tab" };
  };
  const send = (comparison = false, override = null) => router.withReader(() =>
    router.prepare(win, 42, "question", () => true, () => {
      selected = override || (selected === home ? thread() : selected);
      win.Meet.Connector.url = selected;
    }), { comparison });
  const status = () => router.status(win, current);
  assert.ok(!router.status(win, null).matched);
  assert.equal(status().connected, true);
  assert.equal(status().bound, false, "legacy uid-only bindings cannot prove PDF ownership");
  await send();
  const original = selected;
  assert.equal(visits.at(-1), home);
  assert.ok(status().matched);
  current = v2;
  assert.equal(status().mode, "independent");
  assert.ok(!status().bound);
  await send();
  const own = selected;
  assert.notEqual(own, original);
  assert.equal(visits.at(-1), home);
  await send();
  assert.equal(visits.at(-1), own);
  await send(true);
  const comparison = selected;
  assert.equal(visits.at(-1), home);
  assert.ok(status().bound && !status().matched);
  assert.ok(status().comparisonBound && status().comparisonMatched);
  await send(true);
  assert.equal(visits.at(-1), comparison);
  await send();
  assert.equal(visits.at(-1), own);
  for (const patch of [{ vaultKey: "another" }, { libraryID: 2 }, { uid: "another" },
    { sourceVersion: 2 }, { sha256: current.sha256 }]) {
    await assert.rejects(router.setConversation(v2, "previous", { ...v1, ...patch }), /不符/);
  }
  await router.setConversation(v2, "previous", v1);
  assert.equal(status().mode, "previous");
  await send();
  assert.equal(visits.at(-1), original);
  await send(true);
  assert.equal(visits.at(-1), comparison);
  await router.setConversation(v2, "independent");
  await send();
  assert.equal(visits.at(-1), own);
  current = v1;
  await send();
  assert.equal(visits.at(-1), original);
  for (const patch of [{ vaultKey: "another" }, { libraryID: 2 }, { sourceVersion: 3 }, { sha256: v2.sha256 }]) {
    current = { ...v1, ...patch };
    assert.equal(status().bound, false);
  }
  current = v2;
  await router.setConversation(current, "reset");
  assert.equal(status().bound, false);
  await assert.rejects(send(false, original), /关联/);
  assert.ok(status().pending);
  const held = router.pendingFor(uid, v2);
  assert.equal(router.pendingTurn(uid, { pdf_sha256: v1.sha256, source_version: 1 }, held.since), null);
  assert.equal(router.pendingTurn(uid, { pdf_sha256: v2.sha256, source_version: 2 }, held.since), held);
  await assert.rejects(router.setConversation(v2, "independent"), /尚未确认/);
  current = v1;
  await send();
  assert.equal(visits.at(-1), original);
  assert.equal(router.pendingFor(uid, v2), held);
  await router.setConversation(v2, "reset");
  const packet = { pdf_sha256: v2.sha256, source_version: 2 };
  const detached = router.pendingTurn(uid, packet, held.since);
  assert.ok(detached.detached && detached.questionHash);
  assert.equal(detached.question, undefined);
  assert.equal(detached.tab, undefined);
  assert.equal(router.pendingTurn(uid, packet, detached.detachedAt + 1), null);
  assert.equal(router.pendingFor(uid, v2), null);
  assert.equal(router.status(win, v2).comparisonBound, true);
  current = v2;
  await send();
  const recovered = selected;
  assert.notEqual(recovered, original);
  assert.equal(visits.at(-1), home);
  await router.setConversation(current, "reset-comparison");
  assert.equal(status().comparisonBound, false);
  await assert.rejects(send(true, original), /关联/);
  assert.ok(status().comparisonPending && !status().pending);
  await router.setConversation(current, "reset-comparison");
  assert.ok(!status().comparisonPending);
  await send();
  assert.equal(visits.at(-1), recovered);
  current = v1;
  await send();
  const statuses = router.status(win, v1);
  assert.ok(statuses.bound && statuses.matched && !statuses.pending);
  win.Meet.Connector.time -= 100;
  assert.ok(!status().connected && !status().matched);
}

main().catch(error => { console.error(error); process.exitCode = 1; });
