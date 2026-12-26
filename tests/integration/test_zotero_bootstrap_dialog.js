const assert = require("assert");
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const source = fs.readFileSync(
  path.resolve(__dirname, "../../integrations/zotero-paperflow/bootstrap.js"),
  "utf8"
);

const prompts = [];
const alerts = [];
const windowMock = {
  prompt(message, initial) {
    prompts.push({ message, initial });
    return "  connected-value  ";
  },
  alert(message) {
    alerts.push(message);
  },
};
const sandbox = {
  console,
  ChromeUtils: {
    importESModule() { throw new Error("Services import unavailable"); },
    import() { throw new Error("legacy Services import unavailable"); },
  },
  Zotero: {
    getMainWindow() { return windowMock; },
  },
};
vm.createContext(sandbox);
vm.runInContext(source, sandbox, { filename: "bootstrap.js" });

assert.equal(
  sandbox.promptValue("PaperFlow Core", "请输入地址", "http://127.0.0.1:23140"),
  "connected-value"
);
assert.equal(prompts.length, 1);
assert.equal(prompts[0].initial, "http://127.0.0.1:23140");
sandbox.notify("fallback alert");
assert.equal(alerts.length, 1);
assert.ok(alerts[0].includes("fallback alert"));

console.log("PaperFlow Zotero bootstrap dialog fallback tests passed");

const nativePrompts = [];
const nativeAlerts = [];
const nativePromptService = {
  prompt(_parent, title, message, input) {
    nativePrompts.push({ title, message, initial: input.value });
    input.value = "  native-value  ";
    return true;
  },
  alert(_parent, title, message) {
    nativeAlerts.push({ title, message });
  },
};
const nativeSandbox = {
  console,
  ChromeUtils: {
    importESModule() { throw new Error("Services import unavailable"); },
    import() { throw new Error("legacy Services import unavailable"); },
  },
  Components: {
    classes: {
      "@mozilla.org/embedcomp/prompt-service;1": {
        getService() { return nativePromptService; },
      },
    },
    interfaces: { nsIPromptService: {} },
  },
  Zotero: {
    debug() {},
    getMainWindow() { return {}; },
  },
};
vm.createContext(nativeSandbox);
vm.runInContext(source, nativeSandbox, { filename: "bootstrap-native.js" });
assert.equal(
  nativeSandbox.promptValue("PaperFlow Core", "请输入令牌", ""),
  "native-value"
);
nativeSandbox.notify("native alert");
assert.equal(nativePrompts.length, 1);
assert.equal(nativeAlerts.length, 1);
assert.equal(nativeAlerts[0].title, "PaperFlow");
assert.ok(source.includes("PaperFlow：连接 Core"));
assert.ok(source.includes("PaperFlow：从 Core 导入论文及 PDF"));
assert.ok(source.includes("scheduleProjectionJob"));
assert.ok(source.includes("已复用既有分析并开始双端呈现"));
assert.ok(source.includes("Core 未确认 Zotero 条目映射"));
assert.ok(source.includes("以后 Core 重启会自动续期会话"));

console.log("PaperFlow Zotero native prompt service tests passed");

async function testNativeProbeRenewal() {
  const { createHash, webcrypto } = require("node:crypto");
  const probe = { crypto: webcrypto, TextEncoder };
  const file = path.resolve(__dirname, "../../scripts/zotero_native_probe.js");
  vm.runInNewContext(fs.readFileSync(file, "utf8"), probe, { filename: file });
  const tokenPref = "extensions.paperflow-zotero.coreToken";
  const pairPref = "extensions.paperflow-zotero.pairingId";
  const pairing = "original-test-pairing";
  const expected = createHash("sha256").update(pairing).digest("hex");
  const token = "rotated-test-token";
  function verify({ initialToken, initialPair = pairing, finalPair = initialPair, connected = true, finalToken = token }) {
    const prefs = new Map([[tokenPref, initialToken], [pairPref, initialPair]]);
    const bridge = {
      get: (key, fallback) => prefs.get(key) ?? fallback,
      async status() {
        prefs.set(tokenPref, finalToken);
        prefs.set(pairPref, finalPair);
        return { connected };
      },
    };
    return probe.verifyRenewal(bridge, token, tokenPref, pairPref, expected);
  }
  // A startup status request may have refreshed the session before the probe.
  for (const initialToken of ["previous-test-token", token]) {
    assert.deepStrictEqual({ ...await verify({ initialToken }) },
      { ok: true, sessionRenewed: true, samePairing: true });
  }
  await assert.rejects(() => verify({ initialToken: "" }));
  await assert.rejects(() => verify({ initialToken: token, initialPair: "" }));
  await assert.rejects(() => verify({ initialToken: token, initialPair: "different-pairing" }));
  await assert.rejects(() => verify({ initialToken: "previous-test-token", finalPair: "replacement-pairing" }));
  await assert.rejects(() => verify({ initialToken: token, connected: false }));
  await assert.rejects(() => verify({ initialToken: "previous-test-token", finalToken: "previous-test-token" }));

  // Exercise the shutdown fallback with a mock toolkit that never exits.
  async function quitModes({ phase = "renewal", ok = true, marked = true, sameProfile = true, silent = true } = {}) {
    const modes = [];
    const profile = {
      equals: other => other === profile,
      clone: () => ({
        append: name => assert.strictEqual(name, ".paperflow-native-e2e"),
        exists: () => marked, isFile: () => true,
      }),
    };
    probe.optionsPath = "fixture";
    probe.phase = phase;
    vm.runInContext("options = { phase }", probe);
    probe.Components = { interfaces: { nsIAppStartup: { eAttemptQuit: 1, eForceQuit: 2 } } };
    probe.Services = {
      startup: { wasSilentlyStarted: silent, quit: mode => modes.push(mode) },
      dirsvc: { get: () => profile },
    };
    probe.Zotero = {
      isMac: true, uiReadyPromise: Promise.resolve(), Promise: { delay: async () => {} },
      File: { pathToFile: () => ({ parent: sameProfile ? profile : {} }) },
    };
    await probe.quitProbe({ ok, samePairing: true, sessionRenewed: true });
    return modes;
  }
  assert.deepStrictEqual(await quitModes(), [1, 2]);
  for (const args of [{ phase: "workflow" }, { ok: false }, { marked: false }, { sameProfile: false }, { silent: false }]) {
    assert.deepStrictEqual(await quitModes(args), [1]);
  }
}
testNativeProbeRenewal().catch(error => { console.error(error); process.exitCode = 1; });

class LoadedCoreClient {}
const loaderSandbox = {
  console,
  __SCRIPT_URI_SPEC__: "file:///plugin/bootstrap.js",
  ChromeUtils: {
    importESModule() {
      return {
        Services: {
          io: {
            newURI(spec) {
              return { spec, pathQueryRef: "/plugin/bootstrap.js" };
            },
          },
          scriptloader: {
            loadSubScript(_spec, scope) {
              scope.PaperFlowCoreClient = LoadedCoreClient;
            },
          },
        },
      };
    },
  },
  Zotero: {
    debug() {},
    getMainWindow() { return {}; },
  },
};
vm.createContext(loaderSandbox);
vm.runInContext(source, loaderSandbox, { filename: "bootstrap-loader.js" });
const loaded = loaderSandbox.loadCoreClient();
assert.equal(loaded, LoadedCoreClient);
assert.ok(new loaded() instanceof LoadedCoreClient);

console.log("PaperFlow Zotero Core client loader tests passed");

// Zotero can replace its main window without reloading the plugin sandbox.
const readerScript = fs.readFileSync(path.resolve(__dirname,
  "../../integrations/zotero-paperflow/src/reader-discussions.js"), "utf8");
let readerLoads = 0;
loaderSandbox.rememberPluginRoot({ rootURI: "file:///plugin/" });
vm.runInContext("services.scriptloader.loadSubScript = (...args) => reloadReader(...args)", loaderSandbox);
loaderSandbox.reloadReader = spec => {
  assert.equal(spec, "file:///plugin/src/reader-discussions.js");
  readerLoads++;
  vm.runInContext(readerScript, loaderSandbox);
};
loaderSandbox.PathUtils = path;
loaderSandbox.Zotero.DataDirectory = { dir: "/fixture" };
const replacementWindow = { setTimeout() { return 1; }, clearTimeout() {} };
const firstWindow = { ...replacementWindow };
loaderSandbox.Zotero.getMainWindows = () => [replacementWindow];
loaderSandbox.startReaderDiscussions(firstWindow);
loaderSandbox.onMainWindowUnload({ window: firstWindow });
assert.equal(readerLoads, 1);
assert.equal(vm.runInContext("readerWindow", loaderSandbox), replacementWindow);

class XpcomLoadedCoreClient {}
const xpcomPrompt = {
  prompt() { return false; },
  alert() {},
};
const xpcomLoaderSandbox = {
  console,
  __SCRIPT_URI_SPEC__: "file:///plugin/bootstrap.js",
  ChromeUtils: {
    importESModule() { throw new Error("ESM unavailable"); },
    import() { throw new Error("legacy import removed"); },
  },
  Components: {
    classes: {
      "@mozilla.org/network/io-service;1": {
        getService() {
          return {
            newURI(spec) { return { spec, pathQueryRef: "/plugin/bootstrap.js" }; },
          };
        },
      },
      "@mozilla.org/moz/jssubscript-loader;1": {
        getService() {
          return {
            loadSubScript(_spec, scope) {
              scope.PaperFlowCoreClient = XpcomLoadedCoreClient;
            },
          };
        },
      },
      "@mozilla.org/embedcomp/prompt-service;1": {
        getService() { return xpcomPrompt; },
      },
    },
    interfaces: {
      nsIIOService: {},
      mozIJSSubScriptLoader: {},
      nsIPromptService: {},
    },
  },
  Zotero: {
    debug() {},
    getMainWindow() { return {}; },
  },
};
vm.createContext(xpcomLoaderSandbox);
vm.runInContext(source, xpcomLoaderSandbox, { filename: "bootstrap-xpcom-loader.js" });
const xpcomLoaded = xpcomLoaderSandbox.loadCoreClient();
assert.equal(xpcomLoaded, XpcomLoadedCoreClient);
assert.ok(new xpcomLoaded() instanceof XpcomLoadedCoreClient);

console.log("PaperFlow Zotero XPCOM subscript loader tests passed");

class RootUriCoreClient {}
const loadedUris = [];
const rootUriSandbox = {
  console,
  ChromeUtils: {
    importESModule() {
      return {
        Services: {
          scriptloader: {
            loadSubScript(spec, scope) {
              loadedUris.push(spec);
              scope.PaperFlowCoreClient = RootUriCoreClient;
            },
          },
        },
      };
    },
  },
  Zotero: {
    debug() {},
    getMainWindow() { return {}; },
  },
};
vm.createContext(rootUriSandbox);
vm.runInContext(source, rootUriSandbox, { filename: "bootstrap-root-uri.js" });
assert.equal(
  rootUriSandbox.rememberPluginRoot({ rootURI: "file:///plugin-root/" }),
  "file:///plugin-root/"
);
assert.equal(rootUriSandbox.loadCoreClient(), RootUriCoreClient);
assert.deepEqual(loadedUris, ["file:///plugin-root/src/core-client.js"]);

console.log("PaperFlow Zotero rootURI subscript loader tests passed");

async function testAnalysisQueuesOnlyVerifiedAttachments() {
  const statuses = new Map([
    ["arxiv:2607.00001", "manual-review"],
    ["arxiv:2607.00002", "reused"],
    ["arxiv:2607.00003", "stored"],
  ]);
  const attachmentHash = "a".repeat(64);
  const enqueued = [];
  const projections = [];
  rootUriSandbox.scheduleProjectionJob = (itemKey, jobId) => projections.push([itemKey, jobId]);
  let message = "";
  rootUriSandbox.notify = (value) => { message = value; };
  rootUriSandbox.loadZoteroApi = () => class {
    selectedItems() {
      return [...statuses.keys()].map((uid, index) => ({ uid, key: `ZOTERO${index}` }));
    }
    paperSnapshot(item) { return { paper_uid: item.uid }; }
    async pdfAttachment() {
      return { bytes: new Uint8Array(768 * 1024 + 1), sha256: attachmentHash, filename: "paper.pdf" };
    }
  };
  rootUriSandbox.configuredCore = () => ({
    async importPaper() {},
    async uploadPdfChunk(uid, chunk, options) {
      assert.equal(options.sha256, attachmentHash);
      if (options.offset + chunk.byteLength < options.total) return { status: "staging" };
      return {
        status: statuses.get(uid),
        sha256: uid === "arxiv:2607.00003" ? "b".repeat(64) : attachmentHash,
      };
    },
    async enqueueAnalysis(job) { enqueued.push(job); return { job_id: "selected-analysis-job" }; },
  });

  await rootUriSandbox.analyzeSelectedItems();

  assert.equal(enqueued.length, 1);
  assert.equal(enqueued[0].paper_uid, "arxiv:2607.00002");
  assert.equal(enqueued[0].source_content_hash, attachmentHash);
  assert.deepEqual(projections, [["ZOTERO1", "selected-analysis-job"]]);
  assert.match(message, /已排队 1 篇/);
  assert.match(message, /1 篇 PDF 与 Core 版本不同，待审核/);
  assert.match(message, /1 篇未能验证或排队/);
  console.log("PaperFlow Zotero selected PDF staging tests passed");
}

async function testSavedReplyRecovery() {
  let current = "doi:fixture", clipboard = "first reply", reads = 0, requests = [];
  const ui = { console, TextEncoder, Zotero: { Utilities: { Internal: {
    getClipboard() { reads++; return clipboard; }
  } } } };
  vm.createContext(ui);
  vm.runInContext(source, ui);
  ui.loadZoteroApi = () => class {
    currentReplyPaper() { return current; }
    ensurePaperUid(item) { return item; }
  };
  let reason = "workspace-busy";
  ui.configuredCore = () => ({
    async importCopiedReply(uid, content, accepted) {
      requests.push({ uid, content, accepted });
      if (!reason) return { paper_uid: uid };
      const error = new Error(reason);
      error.receipt = { status: reason, provider: "deepseek-web", expected_provider: "chatgpt-web", expected_paper: uid };
      throw error;
    }
  });
  ui.confirmAction = () => { throw new Error("Unexpected native confirmation"); };
  const client = vm.runInContext("coreClient = configuredCore()", ui);
  const saved = [];
  let archiving = 0;
  ui.flow = {
    client,
    beginArchive(uid) {
      assert.equal(uid, current);
      archiving++;
      return () => { archiving--; };
    },
    manualSaved(receipt) { saved.push(receipt); },
  };
  vm.runInContext("readingWorkflow = flow", ui);
  let state = await ui.saveCopiedGptProReply();
  assert.equal(state.label, "重试这份回复");
  assert.equal(archiving, 0);
  assert.deepEqual(saved, []);
  clipboard = "changed clipboard";
  current = "doi:another-paper";
  state = await state.resume();
  assert.match(state.message, /请先回到 doi:fixture/);
  assert.equal(requests.length, 1);
  current = "doi:fixture";
  reason = "handoff-mismatch";
  state = await state.resume();
  assert.equal(state.label, "按回包来源保存");
  reason = "";
  state = await state.resume();
  assert.match(state.message, /已保存到 Vault/);
  assert.equal(reads, 1);
  assert.deepEqual(requests.at(-1), { uid: current, content: "first reply", accepted: "deepseek-web" });
  assert.deepEqual(saved, [{ paper_uid: current }]);
  assert.equal(archiving, 0);
  client.importCopiedReply = async () => ({ paper_uid: "doi:other" });
  assert.match((await ui.saveCopiedGptProReply()).message, /回执/);
  client.importCopiedReply = async paper_uid => ({ paper_uid, discussion_id: "follow-up" });
  assert.match((await ui.saveCopiedGptProReply()).message, /已保存/);
  client.importCopiedReply = async paper_uid => {
    vm.runInContext("coreClient = configuredCore()", ui);
    return { paper_uid, analysis_reused: false };
  };
  await ui.saveCopiedGptProReply();
  assert.equal(saved.length, 1, "wrong-paper, follow-up and prior Vault receipts cannot release the queue");
  assert.equal(archiving, 0);
  vm.runInContext("coreClient = flow.client", ui);
  ui.flow.manualSaved = async () => { throw Error("queue unavailable"); };
  client.importCopiedReply = async paper_uid => ({ paper_uid, analysis_reused: false });
  assert.match((await ui.saveCopiedGptProReply()).message, /已保存/, "a queue failure cannot undo an archived result");
  assert.equal(archiving, 0);
}
async function testPersonalLibrarySaveWaitsForPdfWithoutQueuingAnalysis() {
  const ui = { Zotero: { Libraries: { userLibraryID: 1 } } };
  vm.createContext(ui);
  vm.runInContext(source, ui);
  const item = { id: 17, key: "PARENT", libraryID: 1, isRegularItem: () => true };
  const paper = { paper_uid: "arxiv:2606.11184" };
  let attachment, storedHash = "", guarded = true;
  const calls = [];
  ui.loadZoteroApi = () => class {
    getItemById() { return item; }
    inCollection() { throw Error("Import must not depend on collection membership"); }
    paperSnapshot() { return paper; }
    pdfAttachment() { return attachment; }
    migrationSnapshot() { return { items: [{ ...paper, item_key: item.key, library_id: item.libraryID }] }; }
  };
  ui.configuredCore = () => ({
    itemStatus: () => ({ linked: false, mapping_identity_guard: guarded }),
    importPaper() { calls.push("metadata"); return { pdf_sha256: storedHash }; },
    uploadPdfChunk(uid, bytes, options) {
      assert.equal(uid, paper.paper_uid);
      assert.equal(bytes.length, options.total);
      storedHash = options.sha256;
      calls.push("pdf");
      return { status: "stored", sha256: storedHash };
    },
    migrationResults() { calls.push("mapping"); return { mappings: ["parent"] }; },
  });
  const sync = () => ui.syncPersonalLibraryPaper("17", { collectionName: "PaperFlow" });
  item.libraryID = 2;
  await sync();
  assert.deepEqual(calls, []);
  item.libraryID = 1;
  await sync();
  assert.deepEqual(calls, ["metadata", "mapping"]);
  attachment = { id: 18, bytes: new Uint8Array(10), sha256: "a".repeat(64) };
  await Promise.all([sync(), sync()]);
  assert.equal(calls.filter(step => step === "pdf").length, 1);
  assert.equal(calls.filter(step => step === "mapping").length, 3);
  guarded = false;
  await assert.rejects(sync, /升级 PaperFlow Core/);
  assert.equal(calls.filter(step => step === "mapping").length, 3, "a delayed item notification cannot bypass the guard");
}

Promise.all([testAnalysisQueuesOnlyVerifiedAttachments(), testPersonalLibrarySaveWaitsForPdfWithoutQueuingAnalysis(), testSavedReplyRecovery()]).catch((error) => {
  console.error(error);
  process.exitCode = 1;
});

async function testSilentArchiveFollowup() {
  const store = new Map();
  const ui = { Zotero: { Prefs: { get: key => store.get(key), set: (k,v) => store.set(k,v) } } };
  vm.createContext(ui);
  vm.runInContext(source, ui);
  const uid = "arxiv:2503.03726", item = { key: "PARENT" };
  const calls = [], attachments = [];
  let content = "first reading", enabled = true, reject = true;
  const api = {
    paperUid: () => uid,
    findItemByKey: () => item,
    createBibliographicItem() { calls.push("paper"); return { item }; },
    attachStoredPdf() { calls.push("pdf"); },
    attachAiMarkdown(_item, text) { if (!attachments.includes(text)) attachments.push(text); },
    migrationSnapshot: () => ({ items: [{ paper_uid: uid, item_key: item.key }] }),
  };
  const client = {
    itemStatus: () => ({ linked: false, mapping_identity_guard: true }),
    readpaperSync: () => ({ id: "vault", enabled, papers: { [uid]: { pdf_sha256: "pdf" } } }),
    getPaper: () => ({ paper: { paper_uid: uid } }), paperPdf: () => ({ sha256: "pdf" }),
    aiMarkdown: () => ({ content, content_sha256: content, paper_uid: uid }),
    migrationResults() { return { mappings: reject ? [] : ["mapping.json"] }; },
  };
  await ui.syncArchivePapers(client, api);
  assert.equal(store.size, 0, "partial imports must retry");
  reject = false;
  await ui.syncArchivePapers(client, api);
  const first = [...calls];
  await ui.syncArchivePapers(client, api);
  content = "new experiments discussion";
  await ui.syncArchivePapers(client, api);
  assert.deepEqual(calls, first, "an updated discussion must reuse the paper and PDF");
  assert.deepEqual(attachments, ["first reading", content]);
  const receipt = [...store.values()][0];
  let unsafeWrite = false;
  client.itemStatus = () => ({ linked: false });
  client.migrationResults = () => { unsafeWrite = true; return { mappings: ["other"] }; };
  content = "unlinked duplicate on an older Core";
  await ui.syncArchivePapers(client, api);
  assert.equal(unsafeWrite, false);
  assert.equal(attachments.length, 2);
  assert.equal([...store.values()][0], receipt, "an unconfirmed association cannot advance the archive cursor");
  client.itemStatus = () => ({ linked: true, mapping: { paper_uid: uid, zotero: { item_key: item.key } } });
  content = "linked update on an older Core";
  await ui.syncArchivePapers(client, api);
  assert.equal(unsafeWrite, false, "a legacy association can be used without rewriting it");
  assert.equal(attachments.at(-1), content);
  assert.notEqual([...store.values()][0], receipt);
  enabled = false;
  content = "paused";
  await ui.syncArchivePapers(client, api);
  assert.equal(attachments.length, 3);
}
testSilentArchiveFollowup().catch(error => { console.error(error); process.exitCode = 1; });

async function testGptProPreparation() {
  const prefs = new Map();
  const tabs = { selectedID: "zotero-pane" };
  const paper = { id: 7, key: "PAPER001", libraryID: 1, isRegularItem: () => true,
    getAttachments: () => [8, 9], getField: field => ({ title: "Paper", url: "https://arxiv.org/abs/2504.16054" })[field] || "" };
  const attachment = id => ({ id, parentItem: paper, libraryID: 1, isPDFAttachment: () => true,
    attachmentContentType: "application/pdf", getFilePathAsync: () => String(id) });
  const attachments = { 8: attachment(8), 9: attachment(9) };
  let selection = [attachments[9]], active, clipboard = "", copies = 0;
  const win = { Zotero_Tabs: tabs, ZoteroPane: { getSelectedItems: () => selection },
    Meet: { Connector: { AI: "Gemini", time: Date.now() / 1000, url: "https://gemini.google.com/app/abc" } } };
  const opened = [], paths = [];
  const utils = { copyTextToClipboard: async text => { copies++; clipboard = text; },
    getClipboard: () => clipboard.replace(/\n/g, "\r\n") };
  const ui = {
    console, crypto: require("node:crypto").webcrypto, TextEncoder,
    IOUtils: { read: async file => { paths.push(file); return new TextEncoder().encode("%PDF-1.7\n" + file); } },
    Zotero: {
      getMainWindow: () => win, isMac: true, Libraries: { userLibraryID: 1 },
      Prefs: { get: key => prefs.get(key), set: (key, value) => prefs.set(key, value) },
      Items: { getAsync: id => attachments[id] }, Utilities: { Internal: utils },
      Reader: { getByTabID: tab => tab === "reader" ? active : null,
        open: async id => { opened.push(id); tabs.selectedID = "reader"; return active = { itemID: id }; } },
    },
  };
  vm.createContext(ui);
  vm.runInContext(source, ui);
  vm.runInContext(fs.readFileSync(path.resolve(__dirname,
    "../../integrations/zotero-paperflow/src/zotero-api.js"), "utf8"), ui);
  ui.loadZoteroApi = () => ui.PaperFlowZoteroApi;
  const uid = "arxiv:2504.16054";
  let mapping = null, mappings = 0, onPrepare = () => {}, guard;
  const client = {
    itemStatus: () => ({ linked: Boolean(mapping), mapping, item_key: paper.key, ...guard }),
    migrationResults: snapshot => {
      const [entry] = snapshot.items;
      assert.equal(snapshot.items.length, 1);
      assert.equal(entry.paper_uid, uid);
      assert.equal(entry.item_key, paper.key);
      assert.equal(entry.library_id, paper.libraryID);
      mapping = { paper_uid: uid, zotero: entry };
      mappings++;
      return { mappings: ["paper.json"], rejected: [] };
    },
    importPaper: () => ({ source_version: 1 }),
    uploadPdfChunk: (_uid, _bytes, options) => ({ status: "stored", sha256: options.sha256 }),
    prepareGptPro(paper_uid, provider, pdf_sha256) {
      onPrepare();
      return { paper_uid, provider, pdf_sha256, source_version: 1, producer: "gpt-pro",
        protocol: "paperflow.web-analysis.v1", prompt: "精读\n提示词" };
    },
  };
  ui.configuredCore = () => client;
  const providerKey = "extensions.paperflow-zotero.gptProvider";
  const mode = "extensions.paperflow-zotero.macReader.enabled";
  const menu = [], commands = [], notices = [];
  win.document = {
    getElementById: () => ({ appendChild: item => menu.push(item) }),
    createXULElement: () => ({ setAttribute(key, value) { this[key] = value; },
      addEventListener(event, handler) { this[event] = handler; } }),
  };
  ui.center = { open: () => true, showAnalysis: options => commands.push(options.prepare) };
  ui.notify = text => notices.push(text);
  vm.runInContext("controlCenter = center", ui);
  ui.addMenuItem();
  const prepare = menu.find(item => item.id === "paperflow-zotero-gpt-pro");
  assert.equal(prepare.label, "PaperFlow：GPT Pro 精读…");
  await prepare.command();
  await ui.openGptProReading(attachments[9]);
  await ui.openGptProReading(attachments[8]);
  assert.deepEqual(commands, [true, true]);
  assert.match(notices[0], /切换/);
  ui.center.open = () => false;
  await prepare.command();
  assert.equal(commands.length, 2);
  assert.match(notices[1], /窗口/);
  prefs.set(providerKey, "deepseek-web");
  assert.equal(ui.gptProvider(), "gemini-web");
  win.Meet.Connector.url = "https://gemini.google.com.example.org/";
  assert.equal(ui.gptProvider(), "deepseek-web");
  win.Meet.Connector.url = "https://gemini.google.com/app/abc";
  win.Meet.Connector.time -= 180;
  assert.equal(ui.gptProvider(), "deepseek-web");
  prefs.set(mode, true);
  assert.equal(ui.gptProvider(), "chatgpt-web");
  await assert.rejects(() => ui.prepareGptPro("gemini-web"), /关闭 ChatGPT 论文模式/);
  selection = [{ ...attachments[9], isPDFAttachment: () => false }];
  await assert.rejects(() => ui.prepareGptPro(), /PDF 附件/);
  selection = [attachments[9]];
  for (guard of [undefined, { mapping_identity_guard: false }, { mapping_identity_guard: "true" }]) {
    await assert.rejects(() => ui.prepareGptPro(), /升级 PaperFlow Core/);
  }
  assert.deepEqual([mappings, copies, paths.length, opened.length], [0, 0, 0, 0]);
  guard = { mapping_identity_guard: true };
  const message = await ui.prepareGptPro("chatgpt-web");
  assert.match(message, /已复制.*ChatGPT.*粘贴.*发送/);
  assert.ok(message.includes(uid + " v1"));
  assert.equal(clipboard, "精读\n提示词");
  assert.equal(prefs.get(providerKey), "chatgpt-web");
  assert.deepEqual(paths, ["9", "8", "9"], "stage selected sibling first, then build the first mapping");
  assert.equal(mappings, 1);
  assert.deepEqual(opened, [9]);
  selection = [paper];
  guard = undefined; // An existing verified link still works on a legacy Core.
  await ui.prepareGptPro("chatgpt-web");
  assert.deepEqual(opened, [9], "do not reopen the active Reader");
  assert.deepEqual(paths, ["9", "8", "9", "9"], "do not regenerate a correct mapping");
  assert.equal(mappings, 1);
  onPrepare = () => { active = { itemID: 8 }; };
  await assert.rejects(() => ui.prepareGptPro("chatgpt-web"), /切换|不符/);
  assert.equal(copies, 2, "same paper with a different active PDF must not overwrite the clipboard");
  onPrepare = () => {};
  tabs.selectedID = "zotero-pane";
  ui.Zotero.Reader.open = async () => false;
  await assert.rejects(() => ui.prepareGptPro("chatgpt-web"), /打开/);
  assert.equal(copies, 2);
  tabs.selectedID = "reader";
  prefs.set(mode, false);
  onPrepare = () => prefs.set(mode, true);
  await assert.rejects(() => ui.prepareGptPro("gemini-web"), /关闭 ChatGPT 论文模式/);
  assert.equal(copies, 2);
  onPrepare = () => {};
  prefs.set(mode, false);
  utils.copyTextToClipboard = async () => false;
  await assert.rejects(() => ui.prepareGptPro("gemini-web"), /剪贴板|复制/);
  utils.copyTextToClipboard = async () => { clipboard = "truncated"; };
  await assert.rejects(() => ui.prepareGptPro("gemini-web"), /剪贴板|复制/);
  utils.copyTextToClipboard = async () => { throw Error("blocked"); };
  await assert.rejects(() => ui.prepareGptPro("gemini-web"), /剪贴板|复制/);
  const packet = client.prepareGptPro;
  client.prepareGptPro = (...args) => ({ ...packet(...args), source_version: 2 });
  await assert.rejects(() => ui.prepareGptPro("gemini-web"), /不符/);
  assert.equal(prefs.get(providerKey), "chatgpt-web");
  const priorReads = paths.length;
  mapping = { ...mapping, paper_uid: "doi:other" };
  await assert.rejects(() => ui.prepareGptPro(), /已关联其他/);
  assert.equal(paths.length, priorReads, "existing identity conflict must stop before staging a PDF");
  mapping = null;
  guard = { mapping_identity_guard: true };
  client.importPaper = () => ({ status: "manual-review" });
  await assert.rejects(() => ui.prepareGptPro(), /条目信息有冲突/);
  client.importPaper = () => ({ source_version: 1 });
  client.uploadPdfChunk = () => ({ status: "manual-review" });
  await assert.rejects(() => ui.prepareGptPro(), /PDF.*版本不同/);
  assert.equal(mappings, 1);
  client.uploadPdfChunk = (_uid, _bytes, options) => ({ status: "stored", sha256: options.sha256 });
  client.migrationResults = () => ({ mappings: [], rejected: [{ reason: "mapping-identity-conflict" }] });
  await assert.rejects(() => ui.prepareGptPro(), /保留原映射/);
  client.migrationResults = () => ({ mappings: [] });
  await assert.rejects(() => ui.prepareGptPro(), /未确认.*映射/);
  let read = 0;
  ui.IOUtils.read = async file => new TextEncoder().encode("%PDF-1.7\n" + file + ++read);
  await assert.rejects(() => ui.prepareGptPro(), /PDF.*发生变化/);
  paper.libraryID = 2;
  await assert.rejects(() => ui.prepareGptPro(), /个人文库/);
  assert.equal(copies, 2);
}
testGptProPreparation().catch(error => { console.error(error); process.exitCode = 1; });

async function testReaderReceiptsByPaper() {
  const prefs = new Map();
  let poll, handler, revision = 0, refreshes = 0, dbOpen = false;
  const win = {
    setTimeout(fn) { poll = fn; return 1; }, clearTimeout() {},
    ChromeUtils: { importESModule: () => ({ Sqlite: { openConnection: async options => {
      assert.equal(options.readOnly, true);
      dbOpen = true;
      return { async close() { dbOpen = false; } };
    } } }) },
  };
  const parent = { key: "PAPER001", libraryID: 1 };
  const attachment = { id: 32, key: "FILE0001", getFilePathAsync: () => "/fixture/file.pdf", sha256: "a".repeat(64) };
  let links = 0;
  const client = { token: "fixture", baseUrl: "fixture",
    itemStatus: () => ({ linked: false, mapping_identity_guard: true }),
    importPaper: () => ({ source_version: 1, pdf_sha256: attachment.sha256 }),
    migrationResults(snapshot) {
      assert.equal(snapshot.items[0].item_key, parent.key);
      links++;
      return { mappings: ["a.json"] };
    },
    importCopiedReply: async paper_uid => ({ paper_uid, discussion_id: "ok" }) };
  const ui = {
    PathUtils: path,
    IOUtils: { exists: async () => true, stat: async file => ({ lastModified: file.endsWith(".pdf") ? 1 : ++revision, size: 1 }) },
    Zotero: { DataDirectory: { dir: "/fixture" }, Libraries: { userLibraryID: 1 },
      Prefs: { get: key => prefs.get(key), set: (key, value) => prefs.set(key, value) } },
    center: { root: { isConnected: true, hidden: false },
      async refresh() { assert.equal(dbOpen, false); refreshes++; } },
    PaperFlowReaderDiscussions: class {
      constructor(options) { Object.assign(this, options); }
      async scan() { await handler(this); return true; }
    },
    PaperFlowReaderThreads: class {},
  };
  vm.createContext(ui);
  vm.runInContext(source, ui);
  vm.runInContext("controlCenter = center", ui);
  ui.configuredCore = () => client;
  ui.loadZoteroApi = () => class {
    paperSnapshot() { return { paper_uid: "doi:a" }; }
    pdfAttachment(_item, id) { assert.equal(id, attachment.id); return attachment; }
    migrationSnapshot([item]) {
      return { items: [{ item_key: item.key, library_id: item.libraryID, paper_uid: "doi:a", attachments: [attachment] }] };
    }
  };
  ui.startReaderDiscussions(win);
  const discussion = { paper_uid: "doi:a", protocol: "paperflow.discussion.v1", provider: "chatgpt-web" };
  handler = async reader => {
    const current = client.itemStatus;
    client.itemStatus = () => ({ linked: false });
    await assert.rejects(() => reader.stage({ parent, attachment }), /升级 PaperFlow Core/);
    client.itemStatus = current;
    await reader.stage({ parent, attachment });
    await reader.save(discussion);
    reader.report(Error("等待核对"), "doi:b");
    reader.report(Error("unscoped"));
  };
  await poll();
  assert.equal(links, 1, "Reader auto-archive must link an existing item even without explicit preparation");
  assert.equal(refreshes, 1);
  assert.equal(ui.readerDiscussionStatus("doi:a"), "已归档追问");
  assert.equal(ui.readerDiscussionStatus("doi:b"), "等待核对");
  assert.equal(ui.readerDiscussionStatus("doi:c"), "");
  assert.equal(ui.readerDiscussionStatus(), "");
  ui.center.root.hidden = true;
  client.importCopiedReply = async paper_uid => ({ paper_uid, analysis_reused: false });
  handler = reader => reader.save({ ...discussion, protocol: "paperflow.web-analysis.v1", paper_uid: "doi:b" });
  await poll();
  assert.equal(ui.readerDiscussionStatus("doi:b"), "已保存整篇分析");
  assert.equal(refreshes, 1, "background receipt must not open or refresh a hidden center");
  ui.center.root.hidden = false;
  client.importCopiedReply = async () => ({ paper_uid: "doi:a", discussion_id: "other" });
  let rejected = false;
  handler = async reader => {
    await assert.rejects(() => reader.save({ ...discussion, paper_uid: "doi:c" }), /回执/);
    rejected = true;
  };
  await poll();
  assert.ok(rejected);
  assert.equal(ui.readerDiscussionStatus("doi:c"), "");
  assert.equal(refreshes, 1);
  vm.runInContext("coreClient = null", ui);
  assert.equal(ui.readerDiscussionStatus("doi:a"), "");
  vm.runInContext("stopReaderDiscussions()", ui);
}
testReaderReceiptsByPaper().catch(error => { console.error(error); process.exitCode = 1; });

async function testReadingBootstrap() {
  const store = new Map();
  let flushes = 0, binding = { vault: "/paperflow-fixture/a", python: "fixture" };
  const win = { setTimeout: () => 42, clearTimeout() {} };
  const ui = {
    console, TextEncoder, Services: { prefs: { savePrefFile() { flushes++; } } },
    Zotero: { getMainWindow: () => win, Libraries: { userLibraryID: 1 }, Prefs: {
      get(key, global) { return global ? store.get(key) : undefined; },
      set(key, value, global) { assert(global); store.set(key, value); },
    } },
  };
  vm.createContext(ui);
  vm.runInContext(source, ui);
  for (const name of ["zotero-api", "gpt-reader", "reading-queue", "reading-workflow"]) {
    const script = path.resolve(__dirname, "../../integrations/zotero-paperflow/src/" + name + ".js");
    vm.runInContext(fs.readFileSync(script, "utf8"), ui, { filename: script });
  }
  ui.loadZoteroApi = () => ui.PaperFlowZoteroApi;
  ui.loadCoreClient = () => ({ summarizeJobs: () => ({ message: "ok" }) });
  ui.configuredCore = () => ({ localSession: true, health: async () => ({ ok: true }), jobs: async () => ({ jobs: [] }) });
  ui.installedVaultRecord = () => binding;
  vm.runInContext("macReaderRouter = { enabled: () => true, browserMode: () => true }", ui);
  const flow = ui.readingFor();
  assert(flow.canSend());
  assert.equal(flow.mode(), "off");
  flow.setMode({ mode: "favorite", provider: "chatgpt-web", confirmed: true });
  flow.manage({ action: "pause" });
  assert.equal(flushes, 2);
  await ui.authenticatedCoreStatus();
  assert.equal(ui.readingFor(), flow, "checking Core must not invalidate a pending job");
  binding = { vault: "/paperflow-fixture/b" };
  assert.throws(() => flow.manage({ action: "resume" }), /切换/);
  vm.runInContext("coreClient = configuredCore()", ui);
  const next = ui.readingFor();
  assert.equal(next.mode(), "off");
  assert.equal(next.canSend(), false);
  next.setMode({ mode: "off" });
  assert(flow.closed);
  binding = { vault: "/paperflow-fixture/a", python: "fixture" };
  vm.runInContext("coreClient = configuredCore()", ui);
  const restored = ui.readingFor();
  assert.equal(restored.mode(), "favorite");
  assert(restored.snapshot().paused);
  await testVersionChange(ui, restored);
  restored.close();
  console.log("PaperFlow Zotero reading bootstrap and Vault isolation tests passed");
}

async function testVersionChange(ui, flow) {
  const uid = "arxiv:2504.16054", oldHash = "a".repeat(64), newHash = "b".repeat(64);
  let version = "v2";
  const item = { id: 7, key: "PAPER001", libraryID: 1, isRegularItem: () => true,
    getField: name => name === "url" ? "https://arxiv.org/abs/2504.16054" + version : "" };
  const attachment = { id: 9, key: "FILE0009", isPDFAttachment: () => true, parentItem: item };
  const target = { itemID: item.id, itemKey: item.key, attachmentID: attachment.id, libraryID: 1, uid };
  const state = { ok: true, linked: true, item_key: item.key, paper_uid: uid,
    mapping: { zotero: { item_key: item.key, library_id: 1 } }, reading_status: { pdf_ready: true },
    paper: { paper_arxiv_version: 1, system_content_hash: oldHash } };
  let selected = attachment, hash = newHash, mutateStage = () => ({}), response = {};
  const stages = [], requests = [];
  ui.Zotero.getMainWindow().ZoteroPane = { getSelectedItems: () => [selected] };
  flow.client.itemWorkspace = async () => state;
  flow.api.pdfAttachment = async () => ({ id: attachment.id, key: attachment.key, sha256: hash });
  flow.stage = async (parent, id) => {
    stages.push([parent, id]);
    return { status: "manual-review", snapshot: { paper_uid: uid, paper_arxiv_version: 2 },
      attachmentID: id, sha256: hash, ...mutateStage() };
  };
  flow.client.confirmVersion = async request => {
    requests.push({ ...request });
    return { ok: true, status: "upgraded", paper_uid: uid, source_version: 2, pdf_sha256: newHash, ...response };
  };
  for (version of ["", "v1"]) assert.equal(ui.newPaperVersion(item, state), null);
  version = "v2";
  assert.equal(ui.newPaperVersion({ ...item, libraryID: 2 }, state), null);
  assert.equal(ui.newPaperVersion(item, { ...state, paper_uid: "arxiv:2504.99999" }), null);
  assert.equal(ui.newPaperVersion(item, { ...state, reading_status: { pdf_ready: false } }), null);
  assert.deepEqual({ ...ui.newPaperVersion(item, state) }, { previous: 1, version: 2 });
  hash = oldHash;
  await assert.rejects(ui.prepareVersionChange(target), /旧版不同/);
  hash = newHash;
  const pending = flow.queue.enqueue({ uid, sha256: oldHash, origin: "manual", provider: "chatgpt-web",
    itemKey: item.key, attachmentKey: attachment.key, libraryID: item.libraryID }).job;
  await assert.rejects(ui.prepareVersionChange(target), /精读任务/);
  flow.queue.cancel(pending.id);
  const change = await ui.prepareVersionChange(target);
  assert.deepEqual([change.previous, change.version, change.hash], [1, 2, newHash.slice(0, 12)]);
  assert.equal(stages.length, 0, "preview cannot stage a version");
  assert.equal(requests.length, 0);
  selected = { ...attachment, id: 10, key: "FILE0010" };
  await assert.rejects(change.apply(), /切换|核对/);
  selected = attachment;
  hash = "c".repeat(64);
  await assert.rejects(change.apply(), /变化/);
  hash = newHash;
  state.paper.system_content_hash = "d".repeat(64);
  await assert.rejects(change.apply(), /变化/);
  state.paper.system_content_hash = oldHash;
  version = "v3";
  await assert.rejects(change.apply(), /变化/);
  version = "v2";
  assert.equal(stages.length, 0);
  mutateStage = () => ({ sha256: "e".repeat(64) });
  await assert.rejects(change.apply(), /暂存文件/);
  mutateStage = () => { selected = null; return {}; };
  await assert.rejects(change.apply(), /切换/);
  selected = attachment;
  mutateStage = () => ({});
  assert.equal(requests.length, 0, "no confirm after a change in file, selection or source version");
  response = { pdf_sha256: oldHash };
  await assert.rejects(change.apply(), /版本回执/);
  response = {};
  assert.match(await change.apply(), /已切换到 v2/);
  assert.deepEqual(stages.at(-1), [item, attachment.id]);
  assert.deepEqual(requests.at(-1), { item_key: item.key, library_id: 1, paper_uid: uid,
    previous_version: 1, previous_sha256: oldHash, source_version: 2, pdf_sha256: newHash, confirmed: true });
  vm.runInContext("coreClient = configuredCore()", ui);
  await assert.rejects(change.apply(), /切换论文库/);
  assert.equal(requests.length, 2);
}
testReadingBootstrap().catch(error => { console.error(error); process.exitCode = 1; });

// Warm receipts bypass all per-paper calls. Changed inputs must first prove that
// the owned attachments still match. A manual review is always read-only.
async function testArchiveIncrementalAndAudit() {
  const uid = "arxiv:2601.01234", parent = { key: "PAPER001", libraryID: 1 };
  let collection = true, revision = "r1", now = 1000, missing = false;
  const pdf = { key: "PDFKEY01", sha256: "pdf", kind: "pdf" };
  const md = { key: "MARKDOWN", sha256: "m1", kind: "markdown" };
  const attachments = [pdf, md], writes = [], reads = [], history = ["m1"];
  const pref = "extensions.paperflow-zotero.archiveReceipts";
  const store = new Map([[pref, JSON.stringify({ id: "bound",
    papers: { [uid]: { key: parent.key, pdf: pdf.sha256, markdown: md.sha256 } } })]]);
  const ui = { Date: { now: () => now }, Zotero: { Prefs: {
    get: name => store.get(name), set(name, v) { store.set(name,v); writes.push("receipt"); },
  } } };
  vm.createContext(ui);
  vm.runInContext(source, ui);
  const api = {
    paperUid: () => uid, archiveItem() { reads.push("parent"); return missing ? null : parent; },
    inCollection() { return collection; },
    archiveDigests() { reads.push("files"); return attachments; },
    migrationSnapshot() { return { items: [{ paper_uid: uid, item_key: parent.key, library_id: 1 }] }; },
    attachAiMarkdown(item, body) {
      writes.push(body); history.push(body);
      attachments.push({ key: body, kind: "markdown", sha256: body });
    },
    createBibliographicItem() { writes.push("unexpected"); throw Error("must not recreate"); },
  };
  const client = {
    readpaperSync(audit) {
      return { enabled: true, id: "bound", papers: { [uid]: {
        source_integrity: audit ? "verified" : "present", projection_revision: revision,
        pdf_sha256: "pdf", mapped_item: "PAPER001", resources: { figures: [{page: 1}] },
      } } };
    },
    itemStatus() {
      reads.push("status");
      return { linked: true, mapping_identity_guard: true, mapping: { paper_uid: uid, zotero: {
        item_key: parent.key, library_id: 1, attachments: attachments.map(a => ({ ...a })),
      } } };
    },
    aiMarkdown() {
      reads.push("render");
      const body = "m" + revision.slice(1);
      return { paper_uid: uid, content: body, content_sha256: body };
    },
    migrationResults() { writes.push("mapping"); return { mappings: ["ok"] }; },
  };
  const sync = () => ui.syncArchivePapers(client, api);
  await sync();
  assert.deepEqual(writes, ["receipt"], "migrate old receipt without replacing unchanged Markdown");
  reads.length = writes.length = 0;
  await sync();
  assert.deepEqual(reads, []);
  assert.deepEqual(writes, []);
  revision = "r2";
  await sync();
  assert.deepEqual(writes, ["m2", "mapping", "receipt"]);
  assert.deepEqual(history, ["m1", "m2"]);
  writes.length = reads.length = 0;
  const audit = () => ui.auditArchive(uid, client, api);
  assert.equal((await audit()).ok, true);
  assert.equal((await audit()).figures, 1);
  assert.deepEqual(writes, []);
  assert.ok(!reads.includes("render"));
  collection = false;
  assert.match((await audit()).issue, /移出/);
  collection = true;
  const current = attachments.pop();
  now += 86400001;
  await sync();
  assert.match(ui.archiveHealth().issues[0].issue, /Markdown/);
  attachments.push(current);
  revision = "r3";
  current.sha256 = "edited";
  await sync();
  assert.match(ui.archiveHealth().issues[0].issue, /Markdown/);
  current.sha256 = "m2";
  missing = true;
  await sync();
  assert.match(ui.archiveHealth().issues[0].issue, /原条目/);
  assert.deepEqual(writes, [], "deletions and edits never trigger a replacement");
  assert.equal(JSON.parse(store.get(pref)).papers[uid].revision, "r2");
  missing = false;
  await sync();
  assert.equal(ui.archiveHealth().issueCount, 0);
  assert.deepEqual(writes, ["m3", "mapping", "receipt"]);
  writes.length = 0;
  store.clear();
  collection = false;
  await sync();
  assert.match(ui.archiveHealth().issues[0].issue, /移出/);
  assert.deepEqual(writes, [], "a new profile must respect user collection changes");
}
testArchiveIncrementalAndAudit().catch(error => { console.error(error); process.exitCode = 1; });
