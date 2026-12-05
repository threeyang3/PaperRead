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
assert.ok(source.includes("Core 未接受 Zotero mapping"));
assert.ok(source.includes("以后 Core 重启会自动续期会话"));

console.log("PaperFlow Zotero native prompt service tests passed");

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
  let state = await ui.saveCopiedGptProReply();
  assert.equal(state.label, "重试这份回复");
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
}
async function testPersonalLibrarySaveWaitsForPdfWithoutQueuingAnalysis() {
  const ui = { Zotero: { Libraries: { userLibraryID: 1 } } };
  vm.createContext(ui);
  vm.runInContext(source, ui);
  const item = { id: 17, key: "PARENT", libraryID: 1, isRegularItem: () => true };
  const paper = { paper_uid: "arxiv:2606.11184" };
  let attachment, storedHash = "";
  const calls = [];
  ui.loadZoteroApi = () => class {
    getItemById() { return item; }
    inCollection() { throw Error("Import must not depend on collection membership"); }
    paperSnapshot() { return paper; }
    pdfAttachment() { return attachment; }
    migrationSnapshot() { return { items: [item] }; }
  };
  ui.configuredCore = () => ({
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
    migrationSnapshot: () => ({ items: [item] }),
  };
  const client = {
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
  enabled = false;
  content = "paused";
  await ui.syncArchivePapers(client, api);
  assert.equal(attachments.length, 2);
}
testSilentArchiveFollowup().catch(error => { console.error(error); process.exitCode = 1; });
