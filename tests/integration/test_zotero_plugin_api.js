"use strict";

const assert = require("node:assert/strict");
const { createHash, webcrypto } = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const manifest = JSON.parse(fs.readFileSync(
  path.resolve(__dirname, "../../integrations/zotero-paperflow/manifest.json"),
  "utf8"
));

const source = fs.readFileSync(
  path.resolve(__dirname, "../../integrations/zotero-paperflow/src/zotero-api.js"),
  "utf8"
);
const sandbox = {
  console,
  crypto: webcrypto,
  IOUtils: { write: async () => {} },
  TextEncoder,
};
vm.runInNewContext(source, sandbox, { filename: "zotero-api.js" });
const Api = sandbox.PaperFlowZoteroApi;

async function testReaderDiscussionDelivery() {
  const { PaperFlowReaderDiscussions, sidebarPacket, readerSection } = require("../../integrations/zotero-paperflow/src/reader-discussions.js");
  const source = { sha256: "a".repeat(64), snapshot: { paper_uid: "doi:fixture", paper_arxiv_version: 1 } };
  const parent = { key: "PARENT01", isRegularItem: () => true, getCollections: () => [] };
  const pdf = { key: "ABCD1234", parentItem: parent, isPDFAttachment: () => true };
  const api = new Api({ Libraries: { userLibraryID: 1 },
    Items: { getByLibraryAndKeyAsync: async (library, key) => library === 1 && key === pdf.key ? pdf : null } });
  assert.equal((await api.readerPaper(1, pdf.key, parent.key)).parent, parent);
  assert.equal(await api.readerPaper(2, pdf.key, parent.key), null);
  assert.equal(await api.readerPaper(1, pdf.key, "OTHER001"), null);
  const question = "论文里的仿真实验是怎么设计的？";
  const row = { time: 101, asked: 100, position: 1, branch_id: "", variant_index: -1,
    question, answer: "First answer", api: "Zotero GPT Connector", model: "ChatGPT", url: "https://chatgpt.com/c/fixture" };
  const scope = { scope_key: "library:1:attachment:ABCD1234", conversation_id: "conversation", metadata_json: '{"parentItemKey":"PARENT01"}', newest: 101, count: 1 };
  const result = value => ({ getResultByName: key => value[key] });
  const rows = [row], stored = [], errors = [], errorUids = [];
  const db = { execute: async (_sql, args) => args.scope ? rows.filter(r => r.time >= args.since || JSON.parse(args.pendingTimes).includes(r.time)).map(result) : [result(scope)] };
  const opts = { state: { since: 99, conversations: {} }, checkpoint: () => {},
    report: (e, uid) => { errors.push(e.message); errorUids.push(uid); },
    resolve: (library, key, parentKey) => api.readerPaper(library, key, parentKey),
    stage: async resolved => { assert.equal(resolved.attachment, pdf); return source; }, save: async packet => { stored.push(packet); return packet; } };
  const service = new PaperFlowReaderDiscussions(opts);
  const offline = service.save;
  service.save = async () => { throw Error("offline"); };
  await service.scan(db);
  assert.deepEqual(errors, ["offline"]);
  assert.deepEqual(errorUids, ["doi:fixture"]);
  service.save = offline;
  await service.scan(db);
  await service.scan(db);
  assert.equal(stored.length, 1);
  assert.equal(stored[0].question, question);
  assert.equal(stored[0].section, "experiments");
  assert.equal(stored[0].answer, row.answer);
  assert.equal(stored[0].paper_uid, "doi:fixture");
  assert.equal(sidebarPacket(row, { ...source, sourceVersion: 2 }).source_version, 2);
  rows.push({ ...row, position: 3, api: "https://api.openai.com/v1/chat/completions", model: "Gemini", url: "https://gemini.google.com/app/fixture", question: "请继续", answer: "Second answer" });
  scope.count++;
  await new PaperFlowReaderDiscussions(opts).scan(db);
  assert.deepEqual(stored.map(p => [p.provider, p.section]), [["chatgpt-web", "experiments"], ["gemini-web", "experiments"]]);
  // GPT Pro can finish an existing row without changing its timestamp or the row count.
  const late = { ...row, position: 5, time: 102, question: "请展开说明", answer: "" };
  rows.push(late, { ...row, position: 7, time: 103, question: "有哪些局限？", answer: "Later turn" });
  scope.count += 2;
  scope.newest = 103;
  await service.scan(db);
  assert.deepEqual(stored.slice(2).map(p => p.question), ["有哪些局限？"]);
  late.answer = "Completed after the later turn";
  const restarted = new PaperFlowReaderDiscussions({ ...opts, state: JSON.parse(JSON.stringify(opts.state)) });
  await restarted.scan(db);
  await restarted.scan(db);
  assert.deepEqual(stored.slice(2).map(p => [p.answer, p.section]),
    [["Later turn", "limitations"], [late.answer, "experiments"]]);
  rows.push({ ...row, position: 9, time: 104, question: "请再展开一点", answer: "Next turn" });
  scope.newest = 104;
  scope.count++;
  await restarted.scan(db);
  assert.equal(stored.at(-1).section, "limitations");
  const sameTime = { ...row, position: 11, time: 105, question: "训练方法？", answer: "" };
  rows.push(sameTime, { ...row, position: 13, time: 105, question: "成功率？", answer: "Measured results" });
  scope.count += 2;
  scope.newest = 105;
  await restarted.scan(db);
  sameTime.answer = "Earlier method";
  await restarted.scan(db);
  assert.equal(stored.at(-1).section, "method");
  rows.push({ ...row, position: 15, time: 106, question: "请继续", answer: "More results" });
  scope.count++;
  scope.newest = 106;
  await restarted.scan(db);
  assert.equal(stored.at(-1).section, "results");
  assert.equal(sidebarPacket({ ...row, url: "https://chatgpt.com.example.com/" }, source), null);
  assert.equal(sidebarPacket({ ...row, answer: JSON.stringify({ ...stored[0], pdf_sha256: "b".repeat(64) }) }, source), null);
  assert.deepEqual(sidebarPacket({ ...row, answer: JSON.stringify(stored[0]) }, source), stored[0]);
  assert.equal(sidebarPacket({ ...row, api: "https://api.openai.com/v1/chat/completions", model: "local-model" }, source), null);
  assert.equal(readerSection("论文有哪些局限性？"), "limitations");

  // GPT Pro often surrounds a copyable JSON block with ordinary prose.
  const envelope = { protocol: "paperflow.web-analysis.v1", provider: "chatgpt-web",
    producer: "gpt-pro", paper_uid: source.snapshot.paper_uid, pdf_sha256: source.sha256,
    source_version: 1, model: "ChatGPT", analysis: { ai_summary_short: "中文摘要" } };
  const fence = packet => "\x60\x60\x60json\r\n" + JSON.stringify(packet) + "\r\n\x60\x60\x60";
  const wrapped = "已读完，以下是结果。\r\n" + fence(envelope) + "\r\n需要继续吗？";
  assert.deepEqual(sidebarPacket({ ...row, answer: wrapped }, source), envelope);
  assert.deepEqual(sidebarPacket({ ...row, answer: "结论如下。\n" + fence(stored[0]) }, source), stored[0]);
  assert.equal(sidebarPacket({ ...row, answer: "示例\n" + fence({ x: 1 }) }, source).protocol, "paperflow.discussion.v1");
  for (const answer of [wrapped + "\n" + fence(envelope), wrapped.slice(0, -32),
    "说明\n" + fence({ ...envelope, paper_uid: "doi:other" }),
    "说明\n" + fence({ ...envelope, provider: "gemini-web" })]) {
    assert.equal(sidebarPacket({ ...row, answer }, source), null, "never archive broken packets as public follow-ups");
  }
  const prompt = "# ReadPaper web exchange instructions v5\n\nFixed envelope fields:\n" +
    JSON.stringify(envelope) + "\n\nPaper metadata:\n" + "x".repeat(2100);
  const bad = { ...row, position: 17, time: 107, question: prompt, answer: "PDF 尚未上传。" };
  const invalid = { ...row, position: 19, time: 108, question: "初始化", answer: JSON.stringify(envelope) };
  const good = { ...row, position: 21, time: 109, question: "模型架构", answer: "后续普通回复" };
  rows.push(bad, invalid, good);
  scope.newest = 109;
  scope.count += 3;
  const prior = stored.length;
  restarted.save = async packet => {
    if (packet.protocol === "paperflow.web-analysis.v1") throw Object.assign(Error("invalid schema"), { httpStatus: 400 });
    return offline(packet);
  };
  await restarted.scan(db);
  assert.deepEqual(stored.slice(prior).map(p => p.answer), [good.answer]);
  assert.ok(errors.some(message => message.includes("完整")));
  assert.ok(errors.some(message => message.includes("invalid schema")));
  assert.ok(errorUids.every(uid => uid === "doi:fixture"));
  // The connector can finish an earlier row after the later question was archived.
  bad.answer = wrapped;
  invalid.answer = "";
  restarted.save = offline;
  await restarted.scan(db);
  await restarted.scan(db);
  assert.deepEqual(stored.slice(prior + 1), [envelope]);

  const noPdf = new PaperFlowReaderDiscussions({ ...opts, state: { since: 99, conversations: {} },
    resolve: async () => ({ paper_uid: "doi:no-pdf" }), stage: async () => { throw Error("PDF unavailable"); } });
  assert.equal(await noPdf.scan(db), false);
  assert.equal(errorUids.at(-1), "doi:no-pdf");

}

async function testReaderThreadIsolation() {
  const { PaperFlowReaderThreads: Threads, chatGPTThread } = require("../../integrations/zotero-paperflow/src/reader-threads.js");
  const { PaperFlowReaderDiscussions } = require("../../integrations/zotero-paperflow/src/reader-discussions.js");
  const hil = "arxiv:2410.21845", tac = "arxiv:2606.11184";
  const home = "https://chatgpt.com/";
  const a = home + "c/00000000-0000-0000-0000-000000000001";
  const b = home + "c/00000000-0000-0000-0000-000000000002";
  const threads = new Threads(async (library, key) =>
    library === 1 ? ({ HIL00001: hil, HIL00002: hil, TAC00001: tac }[key] || "") : "");
  function record(key, url, verified) {
    const data = { scope_key: "library:1:attachment:" + key, url, verified, metadata_json: "{}" };
    return { getResultByName: field => data[field] };
  }
  const rows = [record("HIL00001", a, 1), record("HIL00002", a + "?ref=test", 2), record("TAC00001", home, 3)];
  const db = { execute: async (sql, bindings) => {
    assert.match(sql, /LIKE :threadPattern/);
    assert.equal(bindings.threadPattern, "https://chatgpt.com/c/%");
    return rows;
  } };
  let index = await threads.read(db);
  assert.equal(Threads.destination(index, hil).url, a);
  assert.deepEqual(Threads.destination(index, tac), { mode: "new", url: home });
  rows.push(record("TAC00001", b, 4));
  index = await threads.read(db);
  assert.deepEqual([hil, tac, hil, tac].map(p => Threads.destination(index, p).url), [a, b, a, b]);
  assert.equal(chatGPTThread(home + "share/00000000-0000-0000-0000-000000000001"), "");
  assert.equal(chatGPTThread("https://chatgpt.com.example.com/" + a.slice(home.length)), "");
  // A real send to the wrong thread must never be automatically published.
  rows.push(record("TAC00001", a, 5));
  index = await threads.read(db);
  assert.equal(Threads.destination(index, hil).mode, "new");
  assert.equal(Threads.destination(index, tac).url, b);
  const report = [], saved = [];
  const consumer = new PaperFlowReaderDiscussions({ threads, report: (e, uid) => {
    assert.equal(uid, tac);
    report.push(e.message);
  },
    save: async packet => { saved.push(packet); return packet; } });
  const turn = { asked: 5, time: 6, question: "实验如何设计？", answer: "实验回复", model: "ChatGPT",
    api: "Zotero GPT Connector", url: a };
  const source = { sha256: "a".repeat(64), snapshot: { paper_uid: tac, paper_arxiv_version: 1 } };
  await consumer.deliverTurn(key => turn[key], source, null, db);
  assert.equal(report.length, 1);
  assert.equal(saved.length, 0);
  turn.url = b;
  await consumer.deliverTurn(key => turn[key], source, null, db);
  assert.equal(saved[0].paper_uid, tac);
  assert.equal(saved[0].section, "experiments");
  consumer.pendingRoute = uid => {
    assert.equal(uid, tac);
    return {uid: tac, question: turn.question, since: turn.asked};
  };
  turn.model = "Gemini";
  turn.url = "https://gemini.google.com/app/example";
  await consumer.deliverTurn(key => turn[key], source, null, db);
  assert.equal(saved.length, 1);
  assert.match(report.at(-1), /其他服务/);
}

async function testMacReaderSwitching() {
  const { PaperFlowReaderThreads: Threads } = require("../../integrations/zotero-paperflow/src/reader-threads.js");
  const { PaperFlowMacReaderRouter: Router } = require("../../integrations/zotero-paperflow/src/mac-reader-router.js");
  const home = "https://chatgpt.com/", hilURL = home + "c/00000000-0000-0000-0000-000000000001";
  const tacURL = home + "c/00000000-0000-0000-0000-000000000002";
  const hil = "arxiv:2410.21845", tac = "arxiv:2606.11184";
  const win = { crypto: webcrypto, Meet: { Connector: { AI: "ChatGPT", time: Date.now()/1000, url: hilURL } } };
  let url = hilURL, pending, bindings = {}, receipt = null;
  const navigation = [], submitted = [];
  const router = new Router({
    browserMode: () => true,
    paper: async uid => ({ uid, scope: "scope-" + uid }),
    threads: new Threads(async () => hil),
    history: async fn => fn({ execute: async (_sql, args) => {
      if (args?.scope) return receipt && args.scope === receipt.scope && args.question === receipt.question ?
        [{ getResultByName: key => receipt[key] }] : [];
      const record = { scope_key: "library:1:attachment:HIL00001", url: hilURL, verified: 1 };
      return [{ getResultByName: key => record[key] }];
    } }),
    pending: () => pending, setPending: p => { pending = p; },
    bindings: () => bindings, setBindings: b => { bindings = b; },
    edge: async (action, source, target) => {
      if (action === "inspect") return { url, href: win.Meet.Connector.url };
      if (action === "prepare") {
        assert.equal(source.split("#")[0], url);
        assert.match(target, /#paperflow-[0-9a-f-]{36}$/);
        url = target.split("#")[0];
        navigation.push(url);
      }
      win.Meet.Connector.url = target;
      return { tab: "12" };
    },
    delay: async () => { throw Error("unexpected timeout"); },
  });
  for (const [uid, question] of [[hil, "H1"], [tac, "T1"], [hil, "H2"], [tac, "T2"]]) {
    await router.prepare(win, uid, question, () => true, () => {
      const taskURL = url;
      if (url === home) url = tacURL;
      submitted.push([uid, url]);
      receipt = { scope: "scope-" + uid, question, answered: true, url: taskURL, model: "ChatGPT" };
    });
  }
  assert.deepEqual(navigation, [hilURL, home, hilURL, tacURL]);
  assert.deepEqual(submitted, [[hil, hilURL], [tac, tacURL], [hil, hilURL], [tac, tacURL]]);
  assert.deepEqual(bindings, { [hil]: hilURL, [tac]: tacURL });
  assert.equal(pending, null);
  // GPT Pro reports isConnector() === false until the first tab connects.
  // Start with another service connected. Send only after a fresh
  // acknowledgment from the ChatGPT page bearing this request's marker.
  const native = router.edge, pause = router.delay;
  let steps = [], tagged;
  win.Meet.OpenAI = { isConnector: () => false };
  win.Meet.Connector = { AI: "Gemini" };
  router.edge = async (action, ...args) => {
    if (action !== "ensure") return native(action, ...args);
    steps.push("ensure");
    [tagged] = args; url = tagged.split("#")[0];
    return { tab: "12" };
  };
  router.delay = async () => {
    if (!tagged) return;
    steps.push("ack");
    win.Meet.Connector = { AI: "ChatGPT", time: Date.now()/1000, url: tagged };
  };
  await router.prepare(win, hil, "cold-start", () => true, () => {
    steps.push("send");
    receipt = { scope: "scope-" + hil, question: "cold-start", answered: true, url: hilURL, model: "ChatGPT" };
  });
  assert.deepEqual(steps, ["ensure", "ack", "send"]);
  assert.equal(pending, null);
  const noSend = () => assert.fail("should keep draft");
  const realNow = Date.now;
  let clock = realNow();
  try {
    Date.now = () => clock;
    win.Meet.Connector = { AI: "Gemini", time: clock / 1000, url: "https://gemini.google.com/app/example" };
    router.delay = async () => { clock += 46000; };
    await assert.rejects(router.prepare(win, tac, "gemini-remains-connected", () => true, noSend), /尚未连接/);
    assert.equal(pending, null);
  } finally {
    Date.now = realNow;
  }
  win.Meet.Connector = { AI: "Disconnected" };
  let stillReading = true;
  router.delay = async () => { stillReading = false; };
  await router.prepare(win, tac, "changed-draft", () => stillReading, noSend);
  assert.equal(pending, null);
  win.Meet.Connector = { AI: "Disconnected" };
  router.delay = async () => { win.Meet.Connector = { AI: "Gemini" }; };
  await assert.rejects(router.prepare(win, tac, "other-provider", () => true, noSend), /其他服务/);
  assert.equal(pending, null);
  win.Meet.Connector = { AI: "ChatGPT", time: Date.now()/1000, url }; router.delay = pause; router.edge = native;
  const send = () => assert.fail("must preserve draft");
  await router.prepare(win, hil, "switch-away", () => false, send);
  const normal = router.edge;
  router.edge = async (action, ...args) => action === "inspect"
    ? {url, href: url + "#other-request"} : normal(action, ...args);
  await assert.rejects(router.prepare(win, hil, "stale-tab", () => true, send), /对话发生变化/);
  assert.equal(pending, null);
  router.edge = async () => { throw Error("permission denied"); };
  await assert.rejects(router.prepare(win, hil, "no-permission", () => true, send), /permission denied/);
  assert.equal(pending, null);
  router.edge = normal;
  await assert.rejects(router.prepare(win, hil, "wrong-reply", () => true, () => {
    receipt = { scope: "scope-" + hil, question: "wrong-reply", answered: true, url: tacURL, model: "ChatGPT" };
  }), /不一致/);
  assert.equal(pending.question, "wrong-reply");
  assert.equal(bindings[hil], hilURL);
  const unresolved = { ...pending };
  await assert.rejects(router.prepare(win, hil, "stay-paused", () => true, noSend), /不一致/);
  await router.prepare(win, tac, "other-paper", () => true, () => {
    assert.equal(url, tacURL);
    receipt = { scope: "scope-" + tac, question: "other-paper", answered: true, url: tacURL, model: "ChatGPT" };
  });
  assert.deepEqual(router.pendingFor(hil), unresolved);
  assert.equal(router.pendingFor(tac), null);
  assert.equal(bindings[hil], hilURL);

  pending = null;
  receipt = null;
  await assert.rejects(router.prepare(win, hil, "disabled-composer", () => true,
    () => { throw Error("no usable button"); }), /no usable button/);
  assert.equal(pending, null);
  clock = realNow();
  try {
    Date.now = () => clock;
    router.delay = async () => { clock += 16000; };
    await assert.rejects(router.prepare(win, hil, "ignored-click", () => true, () => {}), /尚未确认发送/);
    assert.equal(pending, null);
  } finally { Date.now = realNow; router.delay = pause; }

  win.Meet.Connector.tasks = [{status: "completed"}];
  await assert.rejects(router.prepare(win, hil, "stale-history", () => true, () => {
    receipt = {scope: "scope-" + hil, question: "stale-history", answered: true, repeated: true};
  }), /已有的答复/);
  assert.equal(pending, null);
  win.Meet.Connector.tasks = [{status: "running"}];
  await assert.rejects(router.prepare(win, hil, "still-running", () => true, noSend), /仍在处理/);
  win.Meet.Connector.tasks = [];

  let transient = true, pauseCount = 0;
  router.edge = async (action, ...args) => {
    if (action === "inspect" && transient) {
      transient = false;
      throw Error("论文标签页的位置已改变");
    }
    return native(action, ...args);
  };
  router.delay = async () => { pauseCount++; };
  assert.equal((await router.inspectReplyPage(win, {tab: "12", target: home})).url, url);
  assert.equal(pauseCount, 1);
  transient = true;
  await assert.rejects(router.inspectReplyPage(win, {tab: "12", target: hilURL}), /位置已改变/);
  router.edge = native; router.delay = pause;

  // Exercise the normal Reader entry point, including retargeting across the
  // host's shadow boundary, repeat keydown and removal on window shutdown.
  const listeners = new Map(), delivered = [];
  const panel = { id: "gpt-side-panel", querySelector: () => root };
  const root = { querySelector: () => input, querySelectorAll: () => [button] };
  const input = { value: "只发送一次", isConnected: true, closest: () => panel };
  const button = { title: "发送", getAttribute: () => "", matches: selector => selector.startsWith(".send-button"),
    checkVisibility: () => true, click() {
      listeners.get("click")({type: "click", composedPath: () => [button, root, panel, win]});
      delivered.push("native click");
    } };
  Object.assign(win, { Zotero_Tabs: { selectedID: "reader" },
    addEventListener: (type, fn) => listeners.set(type, fn),
    removeEventListener: type => listeners.delete(type),
    KeyboardEvent: class { constructor(type, init) { this.type = type; Object.assign(this, init); } },
  });
  let gated = 0;
  Object.assign(router, { enabled: () => true, reader: () => ({ itemID: 12 }), notice() {},
    prepare: async (_win, id, q, current, send) => {
      assert.equal(id, 12); assert.equal(q, input.value); assert.ok(current());
      await Promise.resolve(); send();
    } });
  const detach = router.attach(win);
  const enter = { type: "keydown", key: "Enter", composedPath: () => [input, root, panel, win],
    preventDefault: () => gated++, stopImmediatePropagation() {} };
  listeners.get("keydown")({ ...enter, shiftKey: true });
  listeners.get("keydown")(enter);
  listeners.get("keydown")({ ...enter, repeat: true });
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(gated, 2);
  assert.deepEqual(delivered, ["native click"]);
  detach();
  assert.equal(listeners.size, 0);
}

async function testPrivateReadingRecovery() {
  const { PaperFlowMacReaderRouter: Router } = require("../../integrations/zotero-paperflow/src/mac-reader-router.js");
  const { PaperFlowReaderDiscussions: Discussions } = require("../../integrations/zotero-paperflow/src/reader-discussions.js");
  const uid = "arxiv:2606.11184", scope = "library:1:attachment:TAC00001";
  const prompt = "# ReadPaper web exchange instructions v7\n\nFixed envelope fields:\n私人摘要 " + "x".repeat(4096);
  const home = "https://chatgpt.com/", url = home + "c/00000000-0000-0000-0000-000000000002";
  const win = { crypto: webcrypto, Meet: { Connector: { AI: "ChatGPT", time: Date.now() / 1000, url: home } } };
  const prefs = [], saved = [];
  let bindings = {}, current = home, question = prompt, copies = 1;
  const options = {
    browserMode: () => true,
    paper: async () => ({ uid, scope }),
    threads: { read: async () => new Map(), conflicts: () => false },
    history: async fn => fn({ execute: async (sql, args) => {
      assert.equal(args.scope, scope);
      if (args.question === null) {
        assert.match(sql, /AS question/);
        assert.match(sql, /:question IS NULL/);
        assert.equal(args.since, prefs.at(-1).since);
      } else assert.equal(args.question, prompt);
      const receipt = { question, url, model: "ChatGPT", answered: true };
      return Array(copies).fill({ getResultByName: key => receipt[key] });
    } }),
    pending: () => prefs.at(-1),
    setPending: value => prefs.push(JSON.parse(JSON.stringify(value))),
    bindings: () => bindings, setBindings: value => { bindings = value; },
    edge: async (action, _source, target) => {
      if (action === "inspect") return { url: current, href: win.Meet.Connector.url };
      win.Meet.Connector.url = target;
      return { tab: "12" };
    },
    delay: async () => assert.fail("unexpected timeout"),
  };
  const router = new Router(options);
  await assert.rejects(router.prepare(win, uid, prompt, () => true, () => {
    current = url;
    win.Meet.Connector = { AI: "Gemini" };
  }, undefined, async () => {}), /不一致/);
  assert.equal(prefs.length, 2, "both initial acknowledgement and observed URL must omit the prompt");
  for (const value of prefs) {
    assert.equal(value.question, undefined);
    assert.equal(value.questionHash, createHash("sha256").update(prompt).digest("hex"));
    assert.ok(!JSON.stringify(value).includes("私人摘要"));
  }
  const resumed = new Router(options), request = resumed.pendingFor(uid);
  const source = { sha256: "a".repeat(64), snapshot: { paper_uid: uid, paper_arxiv_version: 1 } };
  const answer = { paper_uid: uid, provider: "chatgpt-web", producer: "gpt-pro",
    protocol: "paperflow.web-analysis.v1", source_version: 1, pdf_sha256: source.sha256 };
  const turn = { asked: request.since, question: prompt, answer: JSON.stringify(answer),
    api: "Zotero GPT Connector", url, model: "ChatGPT" };
  const consumer = new Discussions({ pendingRoute: key => resumed.pendingFor(key),
    save: async packet => { saved.push(packet); return packet; } });
  await assert.rejects(consumer.deliverTurn(key => turn[key], source), /对话归属/);
  assert.deepEqual(saved, []);
  win.Meet.Connector = { AI: "ChatGPT", url, time: Date.now() / 1000 };
  question = prompt + "changed";
  await assert.rejects(resumed.finish(win, request), /问题与本轮不符/);
  question = prompt;
  copies = 2;
  await assert.rejects(resumed.finish(win, request), /重复提问/);
  assert.deepEqual(bindings, {});
  assert.equal(resumed.pendingFor(uid), request);
  copies = 1;
  await resumed.finish(win, request);
  assert.deepEqual(bindings, { [uid]: url });
  assert.equal(resumed.pendingFor(uid), null);
  await consumer.deliverTurn(key => turn[key], source);
  assert.deepEqual(saved, [answer]);

  // A resolved route may no longer be live when prepare resumes.
  const marked = url + "#paperflow-00000000-0000-4000-8000-000000000001";
  resumed.route = async () => ({ paper: { uid, scope }, tab: "12", target: url, marked });
  for (const change of [{ url }, { AI: "Gemini" }, { tasks: [{ status: "running" }] }]) {
    win.Meet.Connector = { AI: "ChatGPT", time: Date.now() / 1000, url: marked, ...change };
    await assert.rejects(resumed.prepare(win, uid, prompt, () => true,
      () => assert.fail("must not submit to a changed connector"), undefined, async () => {}), /对话发生变化/);
  }
}

async function testEdgeBackgroundRouting() {
  const { route } = require("../../integrations/edge-reader/extension/background.js");
  const home = "https://chatgpt.com/";
  const mark = "#paperflow-00000000-0000-4000-8000-000000000001";
  const hil = home + "c/00000000-0000-4000-8000-000000000002", tac = home + "c/00000000-0000-4000-8000-000000000003";
  let id = 10;
  const tabs = [], storage = {}, calls = [];
  const browser = {
    windows: { getAll: async () => [{id: 1, incognito: false}], get: async () => ({focused: true}) },
    tabs: {
      query: async () => tabs, get: async key => tabs.find(t => t.id === key),
      create: async opts => {
        assert.equal(opts.active, false);
        const tab = {...opts, id: ++id};
        tabs.push(tab); calls.push("create"); return tab;
      },
      update: async (key, opts) => {
        assert.deepEqual(Object.keys(opts), ["url"]);
        Object.assign(tabs.find(t => t.id === key), opts); calls.push("update");
      },
      reload: async () => calls.push("reload"),
    },
    storage: { session: {get: async () => storage, set: async data => Object.assign(storage, data)} },
  };
  const first = await route(browser, ["ensure", hil + mark]);
  assert.deepEqual(await route(browser, ["ensure", hil + mark]), first);
  const second = await route(browser, ["prepare", hil + mark, home + mark]);
  assert.deepEqual(first, second);
  // ChatGPT assigns the new conversation URL after GPT Pro's first reply.
  tabs[0].url = tac;
  assert.equal((await route(browser, ["inspect", first.tab])).url, tac);
  await route(browser, ["prepare", tac, hil + mark]);
  await route(browser, ["prepare", hil + mark, tac + mark]);
  assert.deepEqual(calls, ["create", "update", "update", "update"]);
  tabs[0].active = true;
  await route(browser, ["prepare", tac + mark, hil + mark]);
  assert.equal(tabs[0].url, tac + mark);
  assert.equal(calls.at(-1), "create");
  await assert.rejects(route(browser, ["ensure", "https://gemini.google.com/" + mark]));
  // An old Mac helper used prepare to strip a marker during tab restoration.
  // The operation must never reload or select an existing user page.
  const beforeCleanup = calls.slice();
  await assert.rejects(route(browser, ["prepare", hil + mark, hil]));
  assert.deepEqual(calls, beforeCleanup);
}

async function testCollectionRetries() {
  const collections = [
    { libraryID: 1, name: "PaperFlow", deleted: true },
    { libraryID: 2, name: "PaperFlow" },
  ];
  const runtime = {
    Libraries: { userLibraryID: 1 },
    Collections: {
      getByLibrary: async () => collections.slice(),
      get: id => collections.find(c => c.id === id),
    },
    Collection: function () {
      this.id = 9;
      this.key = "FOLDER09";
      this.saveTx = async () => { collections.push(this); };
    },
  };
  const [a, b] = await Promise.all([
    new Api(runtime).ensureCollection("PaperFlow"),
    new Api(runtime).ensureCollection(" paperflow "),
  ]);
  assert.equal(a.collection, b.collection);
  assert.equal(collections.length, 3);
  const api = new Api(runtime);
  a.collection.name = " PAPERFLOW ";
  assert.equal(api.inCollection({ getCollections: () => [9] }, "PaperFlow"), true);
  collections.push({ libraryID: 1, name: "PaperFlow", key: "FOLDER10", id: 10 });
  await assert.rejects(api.ensureCollection(), /Multiple Zotero collections/);
  assert.equal((await api.ensureCollection("PaperFlow", "FOLDER09")).collection, a.collection);
  runtime.Collections.getByLibrary = async () => null;
  await assert.rejects(api.ensureCollection(), /Cannot enumerate/);
  assert.equal(collections.length, 4);
}

async function testPersonalLibraryReuse() {
  const uid = "arxiv:2406.09246";
  const paper = { paper_uid: uid, paper_title: "OpenVLA", paper_source: "arxiv" };
  const regular = fields => ({
    id: 12, key: "OPENVLA1", libraryID: 1,
    getField: name => fields[name], setField: (name, value) => { fields[name] = value; },
    saveTx: async () => {},
  });
  const existing = { title: "OpenVLA", DOI: "10.48550/arXiv.2406.09246", extra: "My own note" };
  const original = regular(existing);
  const entries = [original, { ...original, deleted: true }, { ...original, libraryID: 2 }];
  const collection = { name: "PaperFlow", hasItem: () => true };
  const runtime = {
    Libraries: { userLibraryID: 1 },
    Items: { getAll: async () => entries.slice() },
    Collections: { getByLibrary: async () => [collection] },
  };
  const api = new Api(runtime);
  for (const fields of [
    { url: "http://arxiv.org/abs/2406.09246" },
    { url: "https://arxiv.org/pdf/2406.09246v2.pdf?download=1" },
    { url: "https://doi.org/10.48550/arXiv.2406.09246" },
    { extra: "My notes\narXiv: 2406.09246v2 [cs.RO]" },
    { archiveLocation: "2406.09246v1", archive: "ArXiv" },
    { archiveID: "2406.09246", repository: "arXiv" },
    { extra: "DOI: 10.48550/arXiv.2406.09246" },
  ]) assert.equal(api.paperUid(regular(fields)), uid, JSON.stringify(fields));
  assert.equal(api.paperUid(regular({ extra: "Mentioned arXiv:2406.09246" })), "");
  assert.equal(api.paperUid(regular({ url: "https://invalid.example/arxiv.org/abs/2406.09246" })), "");
  assert.equal(api.paperUid(regular({ archiveID: "2406.09246", repository: "Other" })), "");
  assert.equal((await api.createBibliographicItem(paper)).item, original);
  assert.equal(existing.extra, "My own note\nPaperFlow UID [OPENVLA1]: arxiv:2406.09246");
  entries.push({ ...regular({ url: "https://arxiv.org/abs/2406.09246v2" }), key: "OPENVLA2" });
  await assert.rejects(api.createBibliographicItem(paper), /Multiple Zotero items/);
  entries.pop();
  existing.url = "https://arxiv.org/abs/2504.16054";
  await assert.rejects(api.createBibliographicItem(paper), /Conflicting arXiv/);
  entries[0] = regular({ title: "  openVLA  " });
  await assert.rejects(api.createBibliographicItem(paper), /this title/);
  entries[0] = regular({ DOI: "10.5555/Legacy" });
  await assert.rejects(api.createBibliographicItem({ ...paper, paper_doi: "10.5555/legacy" }), /already links/);
  runtime.Items.getAll = async () => null;
  await assert.rejects(api.createBibliographicItem(paper), /Cannot enumerate/);
}

async function testAttachmentRetries() {
  const files = new Map(), attachments = [];
  const originalIO = sandbox.IOUtils;
  sandbox.IOUtils = {
    async write(path, data) { files.set(path, data); },
    async stat(path) { return { size: files.get(path).byteLength }; },
    async read(path) { if (!files.has(path)) throw Error("missing"); return files.get(path); },
  };
  let failOnce = true;
  const parent = { id: 77, getAttachments: () => attachments.map(a => a.id) };
  const runtime = {
    getTempDirectory: () => ({
      append() {},
      clone: () => ({ append(path) { this.path = path; }, remove() { files.delete(this.path); } }),
    }),
    Items: { getAsync: async id => attachments.find(a => a.id === id) },
    Attachments: {
      async importFromFile({ file, contentType }) {
        const id = attachments.length + 1;
        files.set(id, files.get(file.path));
        const attachment = {
          id, attachmentContentType: contentType, getFilePathAsync: async () => id,
          async saveTx() { if (failOnce) { failOnce = false; throw Error("interrupted"); } },
        };
        attachments.push(attachment);
        return attachment;
      },
    },
  };
  try {
    const api = new Api(runtime);
    const pdf = new TextEncoder().encode("%PDF-1.7\nFirst version");
    await assert.rejects(api.attachStoredPdf(parent, pdf), /interrupted/);
    attachments[0].annotations = ["my highlight"];
    assert.equal((await api.attachStoredPdf(parent, pdf)).status, "up-to-date");
    assert.equal(attachments.length, 1);
    const text = "讨论 π0.5";
    const results = await Promise.all([api, new Api(runtime)].map(a => a.attachAiMarkdown(parent, text)));
    assert.deepEqual(results.map(r => r.status).sort(), ["created", "up-to-date"]);
    await assert.rejects(api.attachAiMarkdown(parent, "changed", { sha256: results[0].sha256 }), /mismatch/);
    assert.equal((await api.attachAiMarkdown(parent, "changed")).status, "new-version");
    assert.equal((await api.attachAiMarkdown(parent, text)).status, "up-to-date");
    assert.equal(new TextDecoder().decode(files.get(2)), text);
    files.delete(1);
    await assert.rejects(api.attachStoredPdf(parent, pdf), /Cannot verify/);
    files.set(1, pdf);
    const revision = new TextEncoder().encode("%PDF-1.7\nSecond version");
    await Promise.all([api, new Api(runtime)].map(a => a.attachStoredPdf(parent, revision)));
    assert.equal(attachments.length, 4, "keep each distinct version once");
    assert.deepEqual(attachments[0].annotations, ["my highlight"]);
    assert.equal(files.get(1), pdf);
    Object.assign(parent, { key: "PARENT01", libraryID: 1 });
    runtime.Libraries = { userLibraryID: 1 };
    runtime.Items.getByLibraryAndKeyAsync = async () => parent;
    assert.equal(await api.archiveItem(parent.key), parent);
    assert.equal(await api.archiveItem("OTHER001"), null);
    const digests = await api.archiveDigests(parent);
    assert.deepEqual(Array.from(digests, f => f.kind), ["pdf", "markdown", "markdown", "pdf"]);
    assert.equal(digests[1].sha256, createHash("sha256").update(text).digest("hex"));
    files.delete(2);
    assert.equal((await api.archiveDigests(parent))[1].sha256, "");
    assert.equal(attachments.length, 4, "audit never recreates a lost file");
  } finally { sandbox.IOUtils = originalIO; }
}

async function main() {
  await testCollectionRetries();
  await testPersonalLibraryReuse();
  await testAttachmentRetries();
  await testEdgeBackgroundRouting();
  await testReaderDiscussionDelivery();
  await testReaderThreadIsolation();
  await testMacReaderSwitching();
  await testPrivateReadingRecovery();
  assert.equal(manifest.applications.zotero.id, "paperflow-zotero@threeyang");
  assert.equal(manifest.applications.zotero.strict_min_version, "9.0");
  assert.equal(manifest.applications.zotero.strict_max_version, "10.99.99");
  const saved = [];
  const collection = {
    key: "PFCOLL01",
    name: "PaperFlow",
    deleted: false,
    saveTx: async () => saved.push("save"),
    addItem: async (id) => saved.push(`add:${id}`),
    hasItem: () => false
  };
  const Zotero = {
    Libraries: { userLibraryID: 1 },
    Collections: { getByLibrary: () => [] },
    Collection: function Collection() {
      this.key = "PFCOLL01";
      this.saveTx = async () => saved.push("save");
      this.addItem = async (id) => saved.push(`add:${id}`);
      this.hasItem = () => false;
    },
    Items: { getByLibraryAndKey: (_library, key) => ({ id: 5, key }) }
  };
  const api = new Api(Zotero);
  const parent = { id: 9 }, attachment = { id: 10, parentItemID: 9 };
  const win = { Zotero_Tabs: { selectedID: "reader-tab" }, ZoteroPane: { getSelectedItems: () => [collection] } };
  const currentApi = new Api({ getMainWindow: () => win, Reader: { getByTabID: () => ({ itemID: 10 }) },
    Items: { get: id => id === 10 ? attachment : parent } });
  assert.equal(await currentApi.currentReplyPaper(), parent);
  win.Zotero_Tabs.selectedID = "zotero-pane";
  win.ZoteroPane.getSelectedItems = () => [attachment];
  assert.equal(await currentApi.currentReplyPaper(), parent);
  win.ZoteroPane.getSelectedItems = () => [parent, attachment];
  assert.equal(await currentApi.currentReplyPaper(), undefined);
  const created = await api.ensureCollection();
  assert.equal(created.status, "created");
  assert.equal(created.libraryID, 1);
  assert.deepEqual(saved, ["save"]);
  const added = await api.addItemToCollection(collection, { id: 9, key: "ITEM0001" });
  assert.equal(added.status, "added");
  collection.hasItem = () => true;
  const existing = await api.addItemToCollection(collection, { id: 9, key: "ITEM0001" });
  assert.equal(existing.status, "already-member");
  assert.equal(api.findItemByKey("ITEM0001").key, "ITEM0001");
  const item = {
    key: "ABCD1234",
    itemType: "journalArticle",
    isRegularItem: () => true,
    getField: (field) => field === "url" ? "https://arxiv.org/abs/2504.16054v2" : "",
    getAttachments: () => [21],
    getCollections: () => [],
  };
  const pdfAttachment = {
    key: "PDF00001",
    attachmentContentType: "application/pdf",
    getField: field => field === "title" ? "Preprint PDF" : "",
  };
  const eventApi = new Api({
    Libraries: { userLibraryID: 1 },
    Items: {
      getByLibraryAndKey: () => item,
      getAsync: async (id) => id === "ABCD1234" ? item : (id === 21 || id === "21") ? pdfAttachment : annotation,
    },
    Collections: { get: () => null },
  });
  const payload = await eventApi.eventPayload("ABCD1234");
  assert.equal(payload.paper_uid, "arxiv:2504.16054");
  assert.equal(payload.has_pdf, true);
  assert.equal(payload.pdf_stable, false);
  assert.equal(payload.identity_resolved, true);
  assert.equal(await eventApi.hasPdfAttachment(item), true);
  const noPdf = { ...item, getAttachments: () => [22] };
  const noPdfApi = new Api({
    Libraries: { userLibraryID: 1 },
    Items: { getByLibraryAndKey: () => noPdf, getAsync: async () => ({ getField: (field) => field === "contentType" ? "text/plain" : "notes.txt" }) },
    Collections: { get: () => null },
  });
  assert.equal(await noPdfApi.hasPdfAttachment(noPdf), false);
  const annotation = {
    key: "ANN00001",
    parentID: 11,
    isAnnotation: () => true,
    annotationType: "highlight",
    annotationText: "A quoted result",
    annotationComment: "Important",
    annotationColor: "#ffff00",
    annotationPageLabel: "4",
    annotationPosition: '{"rects":[[1,2,3,4]]}',
    // Zotero 9 does not expose annotation properties through getField().
    getField: () => "",
    getTags: () => [{ tag: "evidence" }],
  };
  const annotationPdf = {
    id: 11,
    key: "PDF00001",
    parentID: 10,
    isAttachment: () => true,
    getAnnotations: () => [annotation],
  };
  item.id = 10;
  const migrationSnapshot = await eventApi.migrationSnapshot([item]);
  assert.equal(migrationSnapshot.items.length, 1);
  assert.equal(migrationSnapshot.items[0].paper_uid, "arxiv:2504.16054");
  assert.equal(migrationSnapshot.items[0].attachments.length, 1);
  const annotationApi = new Api({
    Libraries: { userLibraryID: 1 },
    Items: {
      getByLibraryAndKey: (_library, key) => key === "ANN00001" ? annotation : null,
      getAsync: async (id) => id === 11 ? annotationPdf : id === 10 ? item : annotation,
    },
    Collections: { get: () => null },
  });
  const annotationPayload = await annotationApi.annotationPayload("ANN00001");
  assert.equal(annotationPayload.paper_uid, "arxiv:2504.16054");
  assert.equal(annotationPayload.parent_item_key, "ABCD1234");
  assert.equal(annotationPayload.annotation_type, "highlight");
  assert.equal(annotationPayload.text, "A quoted result");
  assert.equal(annotationPayload.comment, "Important");
  assert.equal(annotationPayload.page, "4");
  assert.equal(JSON.stringify(annotationPayload.position), JSON.stringify({ rects: [[1, 2, 3, 4]] }));
  const annotationParent = { ...item, getAttachments: () => [11] };
  const discoveredAnnotations = await annotationApi.annotationsForItems([annotationParent, annotation]);
  assert.equal(JSON.stringify(discoveredAnnotations.map((value) => value.key)), JSON.stringify(["ANN00001"]));
  const selectedAnnotation = { isAnnotation: () => true, key: "ANN00001" };
  const selectedApi = new Api({
    getMainWindow: () => ({ ZoteroPane: { getSelectedItems: () => [selectedAnnotation] } }),
  });
  assert.deepEqual(selectedApi.selectedAnnotations(), [selectedAnnotation]);
  const createdCalls = [];
  const libraryItems = [];
  const imported = [];
  const createApi = new Api({
    Libraries: { userLibraryID: 1 },
    DB: {
      executeTransaction: async (callback) => {
        createdCalls.push("transaction");
        await callback();
      },
    },
    Items: { getAll: async () => libraryItems },
    Attachments: {
      importFromFile: async (file, options) => { imported.push({ file, options }); return { id: 88, key: "MD000001", setField: () => {}, saveTx: async () => {} }; },
    },
    Collections: {
      getByLibrary: async () => [],
    },
    Collection: function Collection() {
      this.key = "PFCOLL02";
      this.name = "PaperFlow";
      this.deleted = false;
      this.saveTx = async () => createdCalls.push("collection-save");
      this.hasItem = () => false;
      this.addItem = async (id) => createdCalls.push(`collection-add:${id}`);
    },
    Item: function Item(type) {
      this.itemType = type;
      this.fields = {};
      this.setField = (field, value) => { this.fields[field] = value; };
      this.setCreators = (value) => { this.creators = value; };
      this.saveTx = async () => {
        if (!this.key) {
          this.id = 77 + libraryItems.length;
          this.key = `ITEM${String(this.id).padStart(4, "0")}`;
          libraryItems.push(this);
        }
        createdCalls.push("item-save");
      };
      this.save = this.saveTx;
      this.getCollections = () => ["PFCOLL02"];
      this.getAttachments = () => [];
      this.getField = (field) => this.fields[field] || "";
    },
  });
  const piPaper = {
    paper_uid: "arxiv:2504.16054",
    paper_source: "arxiv",
    paper_arxiv_id: "2504.16054",
    paper_title: "π0.5",
    paper_authors: ["Physical Intelligence"],
    paper_abs_url: "https://arxiv.org/abs/2504.16054",
  };
  const [createdItem, repeatedItem] = await Promise.all([
    createApi.createBibliographicItem(piPaper),
    new Api(createApi.Zotero).createBibliographicItem(piPaper),
  ]);
  assert.equal(repeatedItem.status, "reused");
  assert.equal(repeatedItem.item, createdItem.item);
  assert.equal(libraryItems.length, 1);
  assert.equal(createdItem.status, "created");
  assert.equal(createdItem.item.fields.title, "π0.5");
  assert.ok(createdCalls.includes("item-save"));
  assert.ok(createdCalls.includes("transaction"));
  assert.ok(createdCalls.some((value) => value.startsWith("collection-add:")));

  function urlPaper(url) {
    const digest = createHash("sha256").update(url).digest("hex").slice(0, 16);
    return { paper_uid: `url:${digest}`, paper_title: "A direct PDF", paper_abs_url: url };
  }

  const urlFixture = urlPaper("https://fixture.invalid/paper.pdf");
  const urlItem = await createApi.createBibliographicItem(urlFixture);
  assert.equal(urlItem.status, "created");
  assert.equal(urlItem.item.getField("extra"), `PaperFlow UID: ${urlFixture.paper_uid}\nPaperFlow UID [${urlItem.item.key}]: ${urlFixture.paper_uid}`);
  assert.equal(createApi.paperUid(urlItem.item), urlFixture.paper_uid);
  assert.equal((await createApi.paperSnapshot(urlItem.item)).paper_source, "url");
  assert.equal((await createApi.migrationSnapshot([urlItem.item])).items[0].paper_uid, urlFixture.paper_uid);
  const repeatedUrl = await createApi.createBibliographicItem(urlFixture);
  assert.equal(repeatedUrl.status, "reused");
  assert.equal(repeatedUrl.item, urlItem.item);
  assert.equal(libraryItems.length, 2);

  // A partial import from an older plugin already has the exact source URL.
  // Reuse it and retain the reader's existing notes in Extra.
  const legacyFixture = urlPaper("https://fixture.invalid/legacy.pdf");
  const extraText = "Reader note\nKeep this reference";
  const legacyItem = {
    id: 99,
    key: "LEGACY01",
    fields: { url: legacyFixture.paper_abs_url, extra: extraText },
    getField(field) { return this.fields[field] || ""; },
    setField(field, value) { this.fields[field] = value; },
    saveTx: async () => {},
  };
  libraryItems.push(legacyItem);
  assert.equal(createApi.paperUid(legacyItem), "");
  assert.equal((await createApi.createBibliographicItem(legacyFixture)).item, legacyItem);
  assert.equal(legacyItem.fields.extra, `${extraText}\nPaperFlow UID: ${legacyFixture.paper_uid}\nPaperFlow UID [LEGACY01]: ${legacyFixture.paper_uid}`);
  assert.equal(createApi.paperUid(legacyItem), legacyFixture.paper_uid);
  legacyItem.fields.DOI = "10.1000/Preferred";
  assert.equal(createApi.paperUid(legacyItem), legacyFixture.paper_uid);
  legacyItem.fields.url = "https://arxiv.org/abs/2504.16054v2";
  assert.equal(createApi.paperUid(legacyItem), legacyFixture.paper_uid);
  await assert.rejects(createApi.createBibliographicItem({ ...urlFixture, paper_abs_url: legacyFixture.paper_abs_url }), /URL does not match its identity/);
  const ambiguousFixture = urlPaper("https://fixture.invalid/ambiguous.pdf");
  libraryItems.push(
    { ...legacyItem, fields: { url: ambiguousFixture.paper_abs_url, extra: "reader A" } },
    { ...legacyItem, fields: { url: ambiguousFixture.paper_abs_url, extra: "reader B" } },
  );
  await assert.rejects(createApi.createBibliographicItem(ambiguousFixture), /Multiple Zotero items/);
  assert.equal(libraryItems.length, 5);

  // Identical titles and no external identifiers are common for manuscripts.
  let saves = 0;
  function manuscript(key, extra = "") {
    return {
      key, libraryID: 1, fields: { title: "Untitled working paper", extra },
      getField(field) { return this.fields[field] || ""; },
      setField(field, value) { this.fields[field] = value; },
      async saveTx() { saves++; },
    };
  }
  const first = manuscript("ENTRY001", "my notes");
  const second = manuscript("ENTRY002");
  const runtime = {
    Libraries: { userLibraryID: 1 },
    URI: { getItemURI: item => "http://zotero.org/users/123/items/" + item.key },
    Items: { getAsync: async id => id === 11 ? annotationPdf : id === 10 ? first : annotation },
  };
  const resolver = new Api(runtime);
  const [uid, sameUid] = await Promise.all([resolver.ensurePaperUid(first), resolver.ensurePaperUid(first)]);
  assert.match(uid, /^local:[0-9a-f-]{36}$/);
  assert.equal(uid, sameUid);
  assert.equal(saves, 1);
  assert.equal(first.fields.extra, "my notes\n" + `PaperFlow UID [ENTRY001]: ${uid}`);
  assert.equal(await resolver.ensurePaperUid(manuscript("ENTRY001")), uid);
  assert.notEqual(await resolver.ensurePaperUid(second), uid);
  assert.notEqual(await resolver.ensurePaperUid(manuscript("ENTRY003", first.fields.extra)), uid);
  assert.equal(await resolver.ensurePaperUid({ isAttachment: () => true }), "");
  first.fields.DOI = "10.5555/Later";
  first.fields.url = "https://arxiv.org/abs/2601.00001v2";
  const enriched = await new Api(runtime).paperSnapshot(first);
  assert.equal(enriched.paper_uid, uid);
  assert.equal(enriched.paper_doi, "10.5555/later");
  assert.equal(enriched.paper_abs_url, first.fields.url);
  assert.equal(enriched.paper_arxiv_id, "");
  assert.equal(enriched.paper_arxiv_version, 1);
  const published = manuscript("ENTRY005");
  published.fields.url = "https://arxiv.org/abs/2601.00001v2";
  const preprint = await resolver.paperSnapshot(published);
  assert.equal(preprint.paper_uid, "arxiv:2601.00001");
  assert.equal(preprint.paper_arxiv_version, 2);
  assert.equal((await resolver.annotationPayload("ANN00001")).paper_uid, uid);
  assert.equal((await resolver.migrationSnapshot([first])).items[0].paper_uid, uid);
  const restored = await createApi.createBibliographicItem(enriched);
  assert.equal(createApi.paperUid(restored.item), uid);
  assert.equal((await createApi.createBibliographicItem(enriched)).item, restored.item);
  await assert.rejects(createApi.createBibliographicItem({ ...enriched, paper_uid: "doi:10.5555/later" }),
    /already links this source/);
  const failed = manuscript("ENTRY004", "untouched");
  failed.saveTx = async () => { throw Error("save failed"); };
  await assert.rejects(resolver.ensurePaperUid(failed), /save failed/);
  assert.equal(failed.fields.extra, "untouched");
  failed.saveTx = async () => {};
  assert.match(await resolver.ensurePaperUid(failed), /^local:/);

  const markdownApi = new Api({
    Libraries: { userLibraryID: 1 },
    Items: { getAsync: async () => null },
    getTempDirectory: () => ({ clone: () => ({ path: "C:/tmp/paperflow", append: (name) => { imported.push({ name }); }, remove: () => {} }), append: () => {} }),
    Attachments: { importFromFile: async (options) => { imported.push(options); return { id: 99, key: "MD000002", setField: () => {}, saveTx: async () => {} }; } },
  });
  const markdownResult = await markdownApi.attachAiMarkdown({ id: 77, getAttachments: () => [] }, "# AI", { filename: "paper.analysis.md", sha256: createHash("sha256").update("# AI").digest("hex") });
  assert.equal(markdownResult.status, "created");
  assert.equal(imported.some((value) => value.parentItemID === 77 && value.contentType === "text/markdown"), true);
  const pdfBytes = new TextEncoder().encode("%PDF-1.7\nPaperFlow\n%%EOF\n");
  const pdfResult = await markdownApi.attachStoredPdf(
    { id: 78, getAttachments: () => [] },
    pdfBytes,
    { filename: "pi0.5.pdf" }
  );
  assert.equal(pdfResult.status, "created");
  assert.equal(pdfResult.sha256.length, 64);
  assert.equal(imported.some((value) => value.parentItemID === 78 && value.contentType === "application/pdf"), true);
  const deletedPayload = await annotationApi.annotationPayload("ANN00001", "delete");
  assert.equal(JSON.stringify(deletedPayload), JSON.stringify({
    event: "delete",
    paper_uid: "arxiv:2504.16054",
    annotation_id: "ANN00001",
    item_key: "ANN00001",
    parent_item_key: "ABCD1234",
    annotation_type: "highlight",
    text: "A quoted result",
    comment: "Important",
    color: "#ffff00",
    page: "4",
    position: { rects: [[1, 2, 3, 4]] },
    tags: ["evidence"],
    created_at: "",
    updated_at: "",
    deleted: true,
  }));
  console.log("PaperFlow Zotero public API adapter tests passed");
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});

async function testReadOnlyChatFormatCheck() {
  const { PaperFlowReaderDiscussions } = require("../../integrations/zotero-paperflow/src/reader-discussions.js");
  const state = { since: 100, conversations: {} };
  const reader = new PaperFlowReaderDiscussions({ state });
  const queries = [];
  await reader.checkSchema({ async execute(sql) { queries.push(sql); } });
  assert.equal(queries.length, 2);
  assert.ok(queries.every(q => /^\s*SELECT/i.test(q) && /LIMIT 0$/.test(q)));
  await assert.rejects(reader.checkSchema({ execute() { throw Error("missing column"); } }), /missing column/);
  assert.deepEqual(state, { since: 100, conversations: {} });
}
testReadOnlyChatFormatCheck().catch(error => { console.error(error); process.exitCode = 1; });
