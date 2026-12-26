/* global Zotero */

"use strict";

const observers = [];
const annotationTimers = new Map();
const projectionTimers = new Map();
let cancelArchiveTimer = null;
let stopReaderDiscussions = null;
const readerStatuses = new Map();
let readerStatusClient = null;
let readerWindow = null;
let archiveGeneration = 0;
const archiveWrites = new Set();
let menuItem = null;
let collectionMenuItem = null;
let migrateMenuItem = null;
let migrationSnapshotMenuItem = null;
let annotationSyncMenuItem = null;
let importCorePaperMenuItem = null;
let connectMenuItem = null;
let analyzeMenuItem = null;
let markdownMenuItem = null;
let subscriptionMenuItem = null;
let subscriptionInboxMenuItem = null;
let subscriptionImportMenuItem = null;
let communityMenuItem = null;
let communityPublishMenuItem = null;
let controlCenterMenuItem = null;
let coreClient = null;
let zoteroUi = null;
let readerIntegration = null;
let controlCenter = null;
let services = null;
let pluginRootURI = "";
let zoteroApiLoaded = false;
const toolsMenus = new Map();
const macReaderWindows = new Map();
let macReaderRouter = null;
let readingWorkflow = null;
const macReaderPref = "extensions.paperflow-zotero.macReader.";

try {
  services = ChromeUtils.importESModule("resource://gre/modules/Services.sys.mjs").Services;
} catch (_error) {
  // Older Zotero 7 builds expose Services.jsm through the legacy loader.
  try {
    services = ChromeUtils.import("resource://gre/modules/Services.jsm").Services;
  } catch (_legacyError) {}
}
// Zotero 9 bootstrap sandboxes can expose Services as an injected global even
// when direct module imports are unavailable.  Keep this fallback before any
// dialog or script-loader call so menu actions never silently no-op.
if (!services && typeof globalThis.Services !== "undefined") {
  services = globalThis.Services;
}
if (!services && typeof Components !== "undefined") {
  try {
    // Zotero 9 can withhold Services.sys.mjs from a bootstrap sandbox while
    // still exposing the supported XPCOM services. Build only the small
    // service surface PaperFlow needs instead of falling back to the removed
    // ChromeUtils.import().
    services = {
      io: Components.classes["@mozilla.org/network/io-service;1"]
        .getService(Components.interfaces.nsIIOService),
      scriptloader: Components.classes["@mozilla.org/moz/jssubscript-loader;1"]
        .getService(Components.interfaces.mozIJSSubScriptLoader),
      prompt: Components.classes["@mozilla.org/embedcomp/prompt-service;1"]
        .getService(Components.interfaces.nsIPromptService),
    };
  } catch (_xpcomError) {
    services = null;
  }
}

function nativePromptService() {
  if (services?.prompt) return services.prompt;
  try {
    if (typeof Components !== "undefined") {
      return Components.classes["@mozilla.org/embedcomp/prompt-service;1"]
        .getService(Components.interfaces.nsIPromptService);
    }
  } catch (error) {
    try { Zotero.debug?.(`PaperFlow prompt service unavailable: ${error}`); } catch (_debugError) {}
  }
  return null;
}

function rememberPluginRoot(data = {}) {
  const value = String(data?.rootURI || "").trim();
  if (value) pluginRootURI = value.endsWith("/") ? value : `${value}/`;
  return pluginRootURI;
}

function pluginScriptURI(relativePath) {
  const relative = String(relativePath || "").replace(/^\/+/, "");
  if (pluginRootURI) return `${pluginRootURI}${relative}`;
  if (typeof __SCRIPT_URI_SPEC__ !== "undefined" && services?.io) {
    const uri = services.io.newURI(__SCRIPT_URI_SPEC__);
    uri.pathQueryRef = uri.pathQueryRef.replace(
      /bootstrap\.js(?:\?.*)?$/,
      relative
    );
    return uri.spec;
  }
  return "";
}

function notify(message) {
  if (typeof Zotero !== "undefined" && Zotero.alert) {
    Zotero.alert(null, "PaperFlow", message);
    return;
  }
  const prompt = nativePromptService();
  if (prompt && typeof prompt.alert === "function") {
    prompt.alert(null, "PaperFlow", message);
    return;
  }
  const win = typeof Zotero !== "undefined" && Zotero.getMainWindow
    ? Zotero.getMainWindow()
    : null;
  if (win && typeof win.alert === "function") {
    win.alert(`PaperFlow\n\n${message}`);
  }
}

function prefGet(name, fallback = "") {
  try {
    const prefs = Zotero && Zotero.Prefs;
    if (prefs && typeof prefs.get === "function") {
      // Fully qualified plugin preferences must use Zotero's global branch.
      // Earlier builds accidentally wrote into extensions.zotero.extensions.*.
      const legacy = prefs.get(name, false);
      const current = prefs.get(name, true);
      return legacy !== undefined && legacy !== "" ? legacy : (current ?? fallback);
    }
  } catch (_error) {}
  return fallback;
}

function prefSet(name, value) {
  const prefs = Zotero && Zotero.Prefs;
  if (prefs && typeof prefs.set === "function") {
    prefs.set(name, value, true);
    if (typeof prefs.clear === "function" && prefs.get(name, false) !== undefined) {
      prefs.clear(name, false);
    }
  }
}

function loadPluginClass(name, script) {
  if (typeof globalThis[name] === "function") return globalThis[name];
  if (!services?.scriptloader) return null;
  try {
    const uri = pluginScriptURI(script);
    if (!uri) return null;
    services.scriptloader.loadSubScript(uri, globalThis);
    return typeof globalThis[name] === "function" ? globalThis[name] : null;
  } catch (error) {
    globalThis.Zotero?.debug?.(`PaperFlow could not load ${script}: ${error}`);
    return null;
  }
}

function loadCoreClient() {
  return loadPluginClass("PaperFlowCoreClient", "src/core-client.js");
}

function installedVaultRecord() {
  if (!Zotero.Profile?.dir || !Zotero.File?.getContents) return null;
  const marker = Zotero.File.pathToFile(Zotero.Profile.dir);
  marker.append("paperflow-vault.json");
  if (!marker.exists()) return null;
  const binding = JSON.parse(Zotero.File.getContents(marker, "UTF-8", 16384));
  if (binding.version !== 1 || typeof binding.vault !== "string" || !binding.vault) {
    throw new Error("PaperFlow 安装记录无效，请重新选择论文库。");
  }
  return binding;
}

async function startInstalledCore() {
  const binding = installedVaultRecord();
  if (!binding?.python) return;
  const { Subprocess } = ChromeUtils.importESModule("resource://gre/modules/Subprocess.sys.mjs");
  const child = await Subprocess.call({
    command: binding.python,
    arguments: ["-I", "-m", "paperflow.cli", "zotero", "service", "start", "--auto-port", "--vault", binding.vault],
    stderr: "stdout",
  });
  const { exitCode } = await child.wait();
  if (exitCode) throw new Error("无法启动所选论文库的 Core，请在插件设置中检查连接。");
}

async function macReaderEdge(action, ...args) {
  const binding = installedVaultRecord();
  if (!binding?.python) throw Error("需要 PaperFlow 日常安装的 Python 环境");
  // Zotero.HTTP.request inspects URI.username, which jar:file: resources do
  // not implement. Use Zotero's packaged-resource reader for our XPI.
  const source = Zotero.File.getResource(pluginScriptURI("src/mac_reader_client.py"));
  const { Subprocess } = ChromeUtils.importESModule("resource://gre/modules/Subprocess.sys.mjs");
  const proc = await Subprocess.call({ command: binding.python,
    arguments: ["-I", "-c", source, action, ...args], stderr: "stdout" });
  let output = "", chunk;
  while ((chunk = await proc.stdout.readString())) output += chunk;
  const { exitCode } = await proc.wait();
  let result;
  try { result = JSON.parse(output); } catch (_) { throw Error("无法运行 PaperFlow 的 macOS 对话助手"); }
  if (exitCode || result.error) throw Error(result.error || "Edge 对话切换失败");
  return result;
}

// Reading history belongs to the current file and workspace. Never retain a
// local Vault path or an authentication secret in the conversation metadata.
async function readerPaperIdentity(api, id, win, allowNewUid = false) {
  const attachment = await api.getItemById(id), parent = attachment?.parentItem;
  if (!attachment?.isPDFAttachment?.() || attachment.deleted || parent?.deleted || !parent?.isRegularItem?.() ||
      parent.libraryID !== Zotero.Libraries.userLibraryID) return null;
  const client = coreClient || (coreClient = configuredCore());
  const binding = () => installedVaultRecord()?.vault || client?.pairingId || client?.baseUrl || "local-reader";
  const key = binding();
  const uid = allowNewUid ? await api.ensurePaperUid(parent) : api.paperUid(parent);
  if (!uid) throw Error("无法确定当前 PDF 的论文标识");
  const pdf = await api.pdfAttachment(parent, id);
  if (!pdf || pdf.key !== attachment.key || pdf.id !== id) throw Error("请先下载当前 PDF。");
  let sourceVersion = api.explicitPaperVersion(parent);
  if (client?.localSession || client?.pairingId || client?.token) {
    const state = await client.itemWorkspace(parent.key);
    if (state?.linked) {
      const known = state.paper?.system_content_hash;
      if (state.paper_uid !== uid || state.item_key !== parent.key ||
          (known && (known !== pdf.sha256 || sourceVersion && sourceVersion !== state.paper.paper_arxiv_version)))
        throw Error("当前 PDF 与已关联的版本不同。请在分析页核对新版或切回原附件。");
      if (known) sourceVersion = state.paper.paper_arxiv_version;
    }
  }
  const vaultKey = await (loadPluginClass("PaperFlowMacReaderRouter", "src/mac-reader-router.js")).questionHash(key, win.crypto);
  if (client !== coreClient || key !== binding() || api.paperUid(parent) !== uid ||
      attachment.deleted || parent.deleted) throw Error("论文库或条目已变更，请重新核对。");
  return { uid, scope: `library:${attachment.libraryID}:attachment:${attachment.key}`,
    libraryID: attachment.libraryID, attachmentKey: attachment.key, sourceVersion: sourceVersion || 1, sha256: pdf.sha256, vaultKey };
}

function connectMacReader(win) {
  if (!Zotero.isMac || !win?.addEventListener || macReaderWindows.has(win)) return;
  if (!macReaderRouter) {
    const Router = loadPluginClass("PaperFlowMacReaderRouter", "src/mac-reader-router.js");
    const Threads = loadPluginClass("PaperFlowReaderThreads", "src/reader-threads.js");
    const Api = loadZoteroApi();
    if (!Router || !Threads || !Api) return;
    const api = new Api(Zotero);
    macReaderRouter = new Router({
      enabled: () => prefGet(macReaderPref + "enabled", false),
      browserMode: () => prefGet("extensions.zotero.zoterogpt.ZoteroGPTConnector.enable", false) === true &&
        prefGet("extensions.zotero.zoterogpt.ZoteroGPTConnector.mode", "") === "browser-extension",
      reader: tab => Zotero.Reader.getByTabID(tab),
      paper: id => readerPaperIdentity(api, id, win, true),
      threads: new Threads(async (library, key, parentKey) => {
        const paper = await api.readerPaper(library, key, parentKey);
        return paper ? api.paperUid(paper.parent) : "";
      }),
      async history(fn) {
        const { Sqlite } = ChromeUtils.importESModule("resource://gre/modules/Sqlite.sys.mjs");
        const path = PathUtils.join(Zotero.DataDirectory.dir, "zoterogpt", "chat-history.sqlite");
        if (!await IOUtils.exists(path)) return fn({ execute: async () => [] });
        const db = await Sqlite.openConnection({ path, readOnly: true });
        try { return await fn(db); } finally { await db.close(); }
      },
      bindings: () => JSON.parse(prefGet(macReaderPref + "bindings", "{}")),
      setBindings: value => prefSet(macReaderPref + "bindings", JSON.stringify(value)),
      pending: () => JSON.parse(prefGet(macReaderPref + "pending", "null")),
      setPending: value => prefSet(macReaderPref + "pending", JSON.stringify(value)),
      edge: macReaderEdge,
      delay: window => new Promise(resolve => window.setTimeout(resolve, 650)),
      settlePage: window => new Promise(resolve => window.setTimeout(resolve, 4000)),
      notice(panel, message) {
        let node = panel.querySelector(".paperflow-thread-status");
        if (!node) {
          node = panel.ownerDocument.createElementNS("http://www.w3.org/1999/xhtml", "small");
          node.className = "paperflow-thread-status";
          node.setAttribute("role", "status");
          panel.querySelector("#input-area-container")?.before(node);
        }
        node.textContent = message;
      },
    });
  }
  macReaderWindows.set(win, macReaderRouter.attach(win));
}

function installedVaultBinding() {
  const binding = installedVaultRecord();
  if (!binding) return null;
  const root = Zotero.File.pathToFile(binding.vault);
  const read = (folder, name) => {
    const file = root.clone();
    for (const part of [".paperflow", folder, name]) file.append(part);
    return Zotero.File.getContentsAsync(file, "UTF-8", 16384);
  };
  return async () => {
    const session = JSON.parse(await read("state", "zotero-core-session.json"));
    const token = (await read("runtime", "zotero-core-session.token")).trim();
    if (!Number.isInteger(session.port) || session.port < 1 || session.port > 65535 ||
        session.base_url !== `http://127.0.0.1:${session.port}` ||
        !/^[0-9a-f]{48}$/.test(session.instance_id || "") || !/^[A-Za-z0-9_-]{16,256}$/.test(token)) {
      throw new Error("请在所选论文库启动新版 PaperFlow Core。");
    }
    return { baseUrl: session.base_url, instanceId: session.instance_id, token };
  };
}

function configuredCore() {
  const Client = loadCoreClient();
  if (!Client) return null;
  try {
    const localSession = installedVaultBinding();
    if (localSession) return new Client(undefined, "", { localSession });
    return new Client(
      prefGet("extensions.paperflow-zotero.coreBaseUrl", "http://127.0.0.1:23140"),
      prefGet("extensions.paperflow-zotero.coreToken", ""),
      {
        pairingId: prefGet("extensions.paperflow-zotero.pairingId", ""),
        pairingSecret: prefGet("extensions.paperflow-zotero.pairingSecret", ""),
        onSession: (token) => {
          prefSet("extensions.paperflow-zotero.coreToken", token);
        },
      }
    );
  } catch (_error) { return null; }
}

async function coreStatus() {
  try {
    const value = await authenticatedCoreStatus();
    notify(`PaperFlow Core：${value.message}`);
  } catch (error) {
    notify(`PaperFlow Core：${error.message || error}`);
  }
}

async function authenticatedCoreStatus() {
  const client = configuredCore();
  if (!client) throw new Error("尚未配对，请在设置 → PaperFlow 中连接 Core");
  const health = await client.health();
  if (!health?.ok) throw new Error("Core 不可用");
  const jobs = await client.jobs(20);
  const records = Array.isArray(jobs?.jobs) ? jobs.jobs : [];
  const Client = loadCoreClient();
  const detail = Client.summarizeJobs(records).message;
  return { connected: true, message: `已连接；${detail}` };
}

async function connectCore(baseUrl, token) {
  const Client = loadCoreClient();
  if (typeof Client !== "function") throw new Error("Core client 模块加载失败；请重载 PaperFlow 插件");
  const candidate = new Client(baseUrl, token);
  await candidate.jobs(1);
  const pairing = await candidate.createPairing("PaperFlow for Zotero");
  prefSet("extensions.paperflow-zotero.coreBaseUrl", candidate.baseUrl);
  prefSet("extensions.paperflow-zotero.coreToken", candidate.token);
  prefSet("extensions.paperflow-zotero.pairingId", pairing.pairing_id);
  prefSet("extensions.paperflow-zotero.pairingSecret", pairing.pairing_secret);
  coreClient = configuredCore();
  restartReading();
  return { connected: true, message: "配对已保存；以后 Core 重启会自动续期会话。" };
}

function promptValue(title, message, initial = "") {
  const prompt = nativePromptService();
  if (prompt && typeof prompt.prompt === "function") {
    const input = { value: initial };
    const accepted = prompt.prompt(null, title, message, input, null, {});
    return accepted ? String(input.value || "").trim() : null;
  }
  // A main-window prompt remains available in Zotero 9 bootstrap sandboxes
  // where Services is not injected.  Returning null without this fallback
  // made "连接 Core" appear to do nothing.
  const win = typeof Zotero !== "undefined" && Zotero.getMainWindow
    ? Zotero.getMainWindow()
    : null;
  if (win && typeof win.prompt === "function") {
    const value = win.prompt(`${title}\n\n${message}`, initial);
    return value === null ? null : String(value || "").trim();
  }
  notify("无法打开输入对话框。请在“帮助 → 调试输出日志”中查看插件错误。");
  return null;
}

function confirmAction(title, message) {
  if (services?.prompt?.confirm) return services.prompt.confirm(null, title, message);
  const answer = promptValue(title, `${message}\n请输入 YES 确认：`, "");
  return String(answer || "").trim().toUpperCase() === "YES";
}

async function configureCore() {
  if (configuredCore()?.localSession) return coreStatus();
  const baseUrl = promptValue("PaperFlow Core", "请输入 loopback Core 地址：", prefGet("extensions.paperflow-zotero.coreBaseUrl", "http://127.0.0.1:23140"));
  if (baseUrl === null) return;
  const token = promptValue("PaperFlow Core", "请输入 Core 会话令牌（不会写入 Vault）：", "");
  if (token === null) return;
  try {
    await connectCore(baseUrl, token);
    notify("PaperFlow Core：配对已保存；以后 Core 重启会自动续期会话。");
  } catch (error) {
    coreClient = null;
    notify(`PaperFlow Core：连接失败：${error.message || error}`);
  }
}

function loadZoteroApi() {
  // A Zotero bootstrap reload can preserve globals from the previous
  // sandbox. Load the adapter once per bootstrap startup even when a stale
  // PaperFlowZoteroApi constructor is already present.
  if (!zoteroApiLoaded && services?.scriptloader) {
    try {
      const uri = pluginScriptURI("src/zotero-api.js");
      if (uri) services.scriptloader.loadSubScript(uri, globalThis);
      zoteroApiLoaded = true;
    } catch (_error) {}
  }
  return typeof globalThis.PaperFlowZoteroApi === "function"
    ? globalThis.PaperFlowZoteroApi
    : null;
}

function loadZoteroUi() {
  return loadPluginClass("PaperFlowZoteroUi", "src/ui.js");
}

async function ensurePaperFlowCollection() {
  const Api = loadZoteroApi();
  if (!Api) {
    notify("PaperFlow：当前 Zotero 版本未提供可加载的公开 API 适配器。");
    return;
  }
  try {
    const result = await new Api(Zotero).ensureCollection("PaperFlow");
    notify(`PaperFlow Collection：${result.status === "created" ? "已创建" : "已复用"}`);
  } catch (error) {
    notify(`PaperFlow Collection：${error.message || error}`);
  }
}

async function addSelectedItemsToPaperFlow() {
  const Api = loadZoteroApi();
  if (!Api) {
    notify("PaperFlow：当前 Zotero 版本未提供可加载的公开 API 适配器。");
    return;
  }
  try {
    const result = await new Api(Zotero).ensureSelectedItemsInCollection("PaperFlow");
    if (result.status === "no-selection") {
      notify("PaperFlow：请先在条目列表中选择论文条目。");
      return;
    }
    const added = (result.added || []).filter((item) => item.status === "added").length;
    const existing = (result.added || []).filter((item) => item.status === "already-member").length;
    notify(`PaperFlow Collection：已加入 ${added} 篇，已存在 ${existing} 篇`);
  } catch (error) {
    notify(`PaperFlow Collection：${error.message || error}`);
  }
}

async function publishZoteroEvent(itemKey, options = {}) {
  if (!coreClient) coreClient = configuredCore();
  const Api = loadZoteroApi();
  if (!coreClient || !Api) return { ok: false, reason: "core-not-configured" };
  const payload = await new Api(Zotero).eventPayload(itemKey, "modify", options);
  const response = await coreClient.sendEvent(payload);
  scheduleProjectionJob(itemKey, response?.job?.job_id, {
    notifyOnComplete: Boolean(options.notifyOnComplete),
  });
  return response;
}

async function syncAiMarkdownProjection(itemKey) {
  if (!coreClient) coreClient = configuredCore();
  const Api = loadZoteroApi();
  if (!coreClient || !Api) throw new Error("Core is not configured");
  const api = new Api(Zotero);
  const item = await api.getItemByKey(itemKey);
  if (!item || item.isAttachment?.() || item.isNote?.()) {
    throw new Error("Zotero parent item is unavailable");
  }
  const paperUid = await api.ensurePaperUid(item);
  if (!paperUid) throw new Error("Zotero item has no resolved paper identity");
  const client = coreClient;
  const access = await mappingAccess(client, item, paperUid);
  const rendered = await client.aiMarkdown(paperUid, String(item.key || itemKey));
  if (!rendered?.content) throw new Error("Core did not return AI Markdown");
  const attached = await api.attachAiMarkdown(item, rendered.content, {
    filename: rendered.filename,
    sha256: rendered.content_sha256,
  });
  const migration = await syncItemMapping(api, item, client, paperUid, { access });
  return { attached, migration, paperUid };
}

function scheduleProjectionJob(itemKey, jobId, options = {}) {
  if (!jobId || projectionTimers.has(jobId)) return false;
  const deadline = Date.now() + 30 * 60 * 1000;
  let delay = 750;
  const poll = async () => {
    projectionTimers.delete(jobId);
    try {
      if (!coreClient) coreClient = configuredCore();
      if (!coreClient) return;
      const job = await coreClient.job(jobId);
      if (job?.status === "completed") {
        try {
          const result = await syncAiMarkdownProjection(itemKey);
          if (options.notifyOnComplete) notify(
            `PaperFlow AI Markdown：${result.attached.status === "up-to-date" ? "已是最新" : "已附加到 Zotero"}。`
          );
        } catch (error) {
          notify(`分析已完成，Zotero 附件同步失败：${error.message || error}。可从「附加 AI Markdown」重试。`);
        }
        return;
      }
      if (["failed", "skipped", "cancelled", "interrupted", "completed-after-cancel-request"].includes(job?.status)) {
        notify(`PaperFlow 分析任务已结束：${job.error || job.status}`);
        return;
      }
      if (Date.now() >= deadline) {
        notify("PaperFlow 分析仍在运行；可在控制中心继续查看状态。");
        return;
      }
      delay = Math.min(5000, Math.round(delay * 1.5));
      projectionTimers.set(jobId, setTimeout(poll, delay));
    } catch (error) {
      if (Date.now() >= deadline) {
        Zotero.debug?.(`PaperFlow projection polling stopped: ${error}`);
        return;
      }
      delay = Math.min(5000, Math.round(delay * 1.5));
      projectionTimers.set(jobId, setTimeout(poll, delay));
    }
  };
  projectionTimers.set(jobId, setTimeout(poll, delay));
  return true;
}

async function publishAnnotation(itemKey, event = "modify") {
  if (!coreClient) coreClient = configuredCore();
  const Api = loadZoteroApi();
  if (!coreClient || !Api) return { ok: false, reason: "core-not-configured" };
  const payload = await new Api(Zotero).annotationPayload(itemKey, event);
  if (!payload) return { ok: false, reason: "not-an-annotation" };
  return coreClient.mirrorAnnotation(payload);
}

function scheduleAnnotationMirror(ids, event = "modify") {
  for (const rawKey of ids || []) {
    const key = String(rawKey || "");
    if (!key) continue;
    const previous = annotationTimers.get(key);
    if (previous) clearTimeout(previous);
    const timer = setTimeout(async () => {
      annotationTimers.delete(key);
      try { await publishAnnotation(key, event); } catch (error) { Zotero.debug?.(`PaperFlow annotation mirror failed: ${error}`); }
    }, 500);
    annotationTimers.set(key, timer);
  }
}

async function syncSelectedAnnotations() {
  if (!coreClient) coreClient = configuredCore();
  const Api = loadZoteroApi();
  if (!coreClient || !Api) {
    notify("PaperFlow：请先连接 Core，再同步标注。");
    return;
  }
  const win = Zotero.getMainWindow?.();
  const selected = win?.ZoteroPane?.getSelectedItems?.() || [];
  if (!selected.length) {
    notify("PaperFlow：请先选择论文、PDF 或标注。");
    return;
  }
  try {
    const api = new Api(Zotero);
    const annotations = await api.annotationsForItems(selected);
    let mirrored = 0;
    for (const annotation of annotations) {
      const result = await publishAnnotation(String(annotation.key || annotation.id || ""));
      if (result?.ok) mirrored += 1;
    }
    notify(`PaperFlow 标注同步：发现 ${annotations.length} 条，已镜像 ${mirrored} 条。`);
  } catch (error) {
    notify(`PaperFlow 标注同步失败：${error.message || error}`);
  }
}

// The notifier and an explicit Reader action can arrive while Connector is
// still saving attachments. Re-read the parent on each serialized pass.
const pendingPaperImports = new Map();

async function mappingAccess(client, item, uid) {
  const status = await client.itemStatus(item.key);
  if (status?.ok === false || typeof status?.linked !== "boolean" ||
      (status.item_key && status.item_key !== item.key)) {
    throw Error("Core 未确认当前 Zotero 条目的关联状态。");
  }
  const guarded = status.mapping_identity_guard === true;
  if (!status.linked && !status.mapping) {
    // Looking up a new key cannot tell us whether another item owns the UID.
    if (!guarded) throw Object.assign(Error("请先升级 PaperFlow Core，再自动关联新条目，以免覆盖已有映射。"),
      { needsCoreUpgrade: true });
    return { linked: false, guarded };
  }
  const mapped = status.mapping?.zotero;
  if (!status.linked || status.mapping?.paper_uid !== uid || mapped?.item_key !== item.key ||
      (mapped.library_id != null && String(mapped.library_id) !== String(item.libraryID))) {
    throw Error("此 Zotero 条目已关联其他论文或文库，请先核对映射。");
  }
  return { linked: true, guarded };
}

async function syncItemMapping(api, item, client, uid, { access, attachment, collectionName = "PaperFlow" } = {}) {
  access ??= await mappingAccess(client, item, uid);
  if (!access.guarded) return null; // Reuse an existing legacy association without rewriting it.
  const snapshot = await api.migrationSnapshot([item], collectionName);
  const entry = snapshot.items?.[0];
  if (snapshot.items?.length !== 1 || item.deleted || entry?.paper_uid !== uid ||
      entry.item_key !== item.key || entry.library_id !== item.libraryID ||
      (attachment && !entry.attachments?.some(file => file.key === attachment.key && file.sha256 === attachment.sha256))) {
    throw Error("论文或 PDF 在关联期间发生变化，请核对后重试。");
  }
  const result = await client.migrationResults(snapshot);
  if (result?.rejected?.some(entry => entry.reason === "mapping-identity-conflict")) {
    throw Error("论文或 Zotero 条目已有其他关联，已保留原映射，请先核对。");
  }
  if (result?.ok === false || result?.mappings?.length !== 1 || result.rejected?.length) {
    throw Error("Core 未确认 Zotero 条目映射。");
  }
  return result;
}

async function stageZoteroPaper(api, item, client, preferredID, { linkReader = false } = {}) {
  if (linkReader && (!item.key || item.libraryID !== Zotero.Libraries.userLibraryID)) {
    throw Error("请在 Zotero 个人文库中选择论文，避免关联到其他文库。");
  }
  const snapshot = await api.paperSnapshot(item);
  const uid = snapshot.paper_uid;
  const previous = pendingPaperImports.get(uid);
  const task = (async () => {
    if (previous) await previous.catch(() => {});
    // A pre-existing Reader paper may never have triggered the item notifier.
    // Check under the per-paper queue and only hash all attachments on first link.
    const access = linkReader ? await mappingAccess(client, item, uid) : null;
    const needsMapping = access && !access.linked;
    const record = await client.importPaper(snapshot, true);
    if (needsMapping && (record?.status === "manual-review" || (record?.paper_uid && record.paper_uid !== uid))) {
      throw Error("Zotero 与论文库的条目信息有冲突，请核对后再关联。");
    }
    const attachment = await api.pdfAttachment(item, preferredID);
    if (!attachment) return { snapshot };
    const { bytes, sha256, id } = attachment;
    let status = "reused";
    if (record?.pdf_sha256 !== sha256) {
      const chunkSize = 768 * 1024;
      let receipt;
      for (let offset = 0; offset < bytes.length; offset += chunkSize) {
        receipt = await client.uploadPdfChunk(uid, bytes.subarray(offset, offset + chunkSize), {
          offset, total: bytes.length, sha256, filename: "paper.pdf", itemKey: String(item.key),
        });
      }
      status = receipt?.status;
      if (status !== "manual-review" && (!["stored", "reused"].includes(status) || receipt.sha256 !== sha256)) {
        throw new Error("Core 未确认 PDF 哈希");
      }
    }
    if (needsMapping && status !== "manual-review") await syncItemMapping(api, item, client, uid, { access, attachment });
    return { snapshot, status, sha256, attachmentID: id, sourceVersion: record?.source_version || snapshot.paper_arxiv_version };
  })();
  pendingPaperImports.set(uid, task);
  try { return await task; }
  finally { if (pendingPaperImports.get(uid) === task) pendingPaperImports.delete(uid); }
}

async function syncPersonalLibraryPaper(itemKey, options) {
  const Api = loadZoteroApi();
  const api = new Api(Zotero);
  const item = await api.getItemById(itemKey);
  if (!item || item.deleted || !item.isRegularItem?.() || item.libraryID !== Zotero.Libraries.userLibraryID) return;
  for (let attempt = 0; ; attempt++) {
    try {
      if (!coreClient) coreClient = configuredCore();
      if (!coreClient) throw new Error("Core 未连接");
      const client = coreClient;
      const result = await stageZoteroPaper(api, item, client);
      await syncItemMapping(api, item, client, result.snapshot.paper_uid, { collectionName: options.collectionName });
      return result;
    } catch (error) {
      if (error.needsCoreUpgrade || attempt >= 2) throw error;
      await Zotero.Promise.delay(1000 * (attempt + 1));
    }
  }
}

const gptProviderPref = "extensions.paperflow-zotero.gptProvider";
const gptServices = {
  "chatgpt-web": { name: "ChatGPT", host: "chatgpt.com" },
  "gemini-web": { name: "Gemini", host: "gemini.google.com" },
  "deepseek-web": { name: "DeepSeek", host: "chat.deepseek.com" },
};

function chatGptPaperMode() {
  return Zotero.isMac && prefGet(macReaderPref + "enabled", false);
}

function gptProvider() {
  if (chatGptPaperMode()) return "chatgpt-web";
  const connection = Zotero.getMainWindow?.()?.Meet?.Connector;
  const age = Date.now() / 1000 - Number(connection?.time);
  if (age >= -1 && age < 90) {
    const host = /^https:\/\/([a-z0-9.-]+)(?:[/?#]|$)/i.exec(connection.url || "")?.[1]?.toLowerCase();
    for (const [provider, service] of Object.entries(gptServices)) {
      if (service.host === host && service.name === connection.AI) return provider;
    }
  }
  const previous = prefGet(gptProviderPref);
  return Object.hasOwn(gptServices, previous) ? previous : "chatgpt-web";
}

async function copyGptPrompt(prompt) {
  // Some Zotero versions return void. Check the actual text before telling
  // the user to paste, allowing native CRLF line endings on Windows.
  try {
    const tools = Zotero.Utilities.Internal;
    const copied = await tools.copyTextToClipboard(prompt);
    if (copied !== false) {
      if (typeof tools.getClipboard === "function") {
        const text = await tools.getClipboard("text/plain");
        if (typeof text === "string" && text.replace(/\r\n/g, "\n") === prompt.replace(/\r\n/g, "\n")) return;
      } else if (copied === true) return;
    }
  } catch (_) {}
  throw new Error("无法确认提示词已复制到剪贴板，请检查剪贴板后重试。");
}

function checkGptProvider(provider) {
  if (!Object.hasOwn(gptServices, provider)) throw new Error("请选择 GPT Pro 已连接的网站。");
  if (chatGptPaperMode() && provider !== "chatgpt-web") {
    throw new Error("已启用 ChatGPT 论文模式。要使用其他服务，请先关闭 ChatGPT 论文模式，再重新准备。");
  }
}

function verifiedGptPrompt(packet, uid, provider, sha256, sourceVersion) {
  if (packet?.paper_uid !== uid || packet.pdf_sha256 !== sha256
      || packet.provider !== provider || packet.source_version !== sourceVersion
      || packet.protocol !== "paperflow.web-analysis.v1" || packet.producer !== "gpt-pro"
      || typeof packet.prompt !== "string" || !packet.prompt.trim()) {
    throw new Error("Core 返回的提示词与当前论文不符。");
  }
  return packet.prompt;
}

function isArchiveWrite(id) {
  if (!archiveWrites.size) return false;
  const Api = loadZoteroApi();
  const item = Zotero.Items?.get?.(id);
  const parent = item?.parentItem || item;
  return Boolean(Api && parent && archiveWrites.has(new Api(Zotero).paperUid(parent)));
}

function readingFor(win = Zotero.getMainWindow?.()) {
  const client = coreClient || (coreClient = configuredCore());
  if (readingWorkflow?.win === win && readingWorkflow.client === client && readingWorkflow.router === macReaderRouter)
    return readingWorkflow;
  readingWorkflow?.close();
  readingWorkflow = null;
  if (!win?.setTimeout || !client || !(client.localSession || client.pairingId || client.token)) return null;
  const Api = loadZoteroApi();
  const Workflow = loadPluginClass("PaperFlowReadingWorkflow", "src/reading-workflow.js");
  const Queue = loadPluginClass("PaperFlowReadingQueue", "src/reading-queue.js");
  const Adapter = loadPluginClass("PaperFlowGptReader", "src/gpt-reader.js");
  if (!Workflow || !Queue || !Adapter || !Api) return null;
  const api = new Api(Zotero);
  const installation = installedVaultRecord();
  const vault = installation?.vault;
  const binding = vault || client.pairingId || client.baseUrl;
  const key = "extensions.paperflow-zotero.reading." + encodeURIComponent(binding);
  const prefs = services?.prefs || win.Services?.prefs ||
    globalThis.Components?.classes["@mozilla.org/preferences-service;1"]?.getService(Components.interfaces.nsIPrefService);
  const state = () => {
    const record = JSON.parse(prefGet(key, "null") || "null");
    return record?.binding === binding ? record : { binding };
  };
  const valid = () => !win.closed && coreClient === client && readingWorkflow?.win === win;
  const report = error => Zotero.debug?.("PaperFlow 精读 · " + (error.code || error.message || "未完成"));
  readingWorkflow = new Workflow({
    win, client, api, Queue, Adapter, router: macReaderRouter, valid, report,
    vaultKey: () => globalThis.PaperFlowMacReaderRouter.questionHash(binding, win.crypto),
    libraryID: Zotero.Libraries?.userLibraryID,
    ready: () => Boolean(installation?.python && prefs?.savePrefFile),
    read: field => state()[field] || "",
    write(field, value) {
      if (!valid() || installedVaultRecord()?.vault !== vault) throw Error("论文库已切换，请重新打开控制中心。");
      prefSet(key, JSON.stringify({ ...state(), [field]: value }));
      // Flush the pre-click marker before handing the action to another plugin.
      prefs?.savePrefFile?.(null);
    },
    archiveWrite: isArchiveWrite,
    refresh: () => controlCenter?.refreshQueue?.(),
    getWindow: () => Zotero.getMainWindow(),
    reader: tab => Zotero.Reader?.getByTabID?.(tab),
    openPdf: (id, location) => Zotero.Reader.open(id, location),
    stage: (item, id) => stageZoteroPaper(api, item, client, id, { linkReader: true }),
    async prepare({ uid, provider, sha256, sourceVersion }) {
      checkGptProvider(provider);
      const packet = await client.prepareGptPro(uid, provider, sha256);
      return verifiedGptPrompt(packet, uid, provider, sha256, sourceVersion);
    },
    async project(job) {
      if (!valid()) return;
      try { await syncAiMarkdownProjection(job.itemKey); }
      catch (error) {
        if (valid()) readerStatuses.set(job.uid, "精读已保存，Zotero 同步失败。请重试「附加 AI Markdown」。");
        report(error);
      }
    },
  });
  return readingWorkflow;
}

function restartReading(win) {
  try { readingFor(win); }
  catch (error) { Zotero.debug?.("PaperFlow 精读队列未启动 · " + error.message); }
}

function currentReading() {
  const workflow = readingFor();
  if (!workflow) throw Error("请先将 PaperFlow Core 连接到论文库。");
  return workflow;
}

// Version discovery is local. An explicit confirmation binds the selected
// attachment, the old and new PDF digests, and the currently paired Vault.
function newPaperVersion(item, state) {
  const Api = loadZoteroApi();
  if (!Api || !state?.linked || !state?.reading_status?.pdf_ready ||
      !state.paper_uid?.startsWith("arxiv:") || item?.libraryID !== Zotero.Libraries.userLibraryID) return null;
  const api = new Api(Zotero);
  const version = api.explicitPaperVersion(item);
  const previous = state.paper?.paper_arxiv_version;
  return api.paperUid(item) === state.paper_uid && Number.isSafeInteger(previous) &&
    Number.isSafeInteger(version) && version > previous ? { previous, version } : null;
}

async function prepareVersionChange(target) {
  const flow = currentReading();
  const { item, attachment } = await flow.selection(target);
  const check = async () => {
    if (flow !== currentReading()) throw Error("已切换论文库，请重新核对版本。");
    const current = await flow.selection(target);
    const file = await flow.singlePdf(current.item, current.attachment);
    if (attachment && attachment.id !== file.id) throw Error("请重新核对 PDF。");
    const state = await flow.workspace(target);
    const versions = newPaperVersion(current.item, state);
    if (!versions) throw Error("未检测到同一论文更高的明确 arXiv 版本。");
    if (flow.snapshot().jobs.some(job => job.uid === target.uid &&
        !["done", "cancelled", "failed"].includes(job.status)))
      throw Error("此论文仍有精读任务。请先处理队列中的任务，再更新版本。");
    const pdf = await flow.api.pdfAttachment(item, file.id);
    if (!pdf || pdf.key !== file.key || pdf.id !== file.id ||
        !/^[a-f0-9]{64}$/.test(state.paper.system_content_hash) || state.paper.system_content_hash === pdf.sha256)
      throw Error("请打开新版的本地 PDF，文件须与旧版不同。");
    return {
      item_key: item.key, library_id: item.libraryID, paper_uid: target.uid,
      previous_version: versions.previous, previous_sha256: state.paper.system_content_hash,
      source_version: versions.version, pdf_sha256: pdf.sha256,
      attachmentID: file.id, attachmentKey: file.key,
    };
  };
  const original = await check();
  const verify = async () => {
    if (JSON.stringify(await check()) !== JSON.stringify(original)) throw Error("文件或版本有变化，请重新核对。");
    await flow.selection(target);
  };
  return {
    previous: original.previous_version, version: original.source_version,
    hash: original.pdf_sha256.slice(0, 12),
    async apply() {
      await verify();
      const staged = await flow.stage(item, original.attachmentID);
      if (staged.status !== "manual-review" || staged.snapshot.paper_uid !== target.uid ||
          staged.attachmentID !== original.attachmentID || staged.sha256 !== original.pdf_sha256 ||
          staged.snapshot.paper_arxiv_version !== original.source_version)
        throw Error("未能核对新版暂存文件，已停止切换。");
      await verify();
      const { attachmentID, attachmentKey, ...request } = original;
      const result = await flow.client.confirmVersion({ ...request, confirmed: true });
      if (!result?.ok || result.status !== "upgraded" || result.paper_uid !== target.uid ||
          result.source_version !== request.source_version || result.pdf_sha256 !== request.pdf_sha256)
        throw Error("未收到匹配的版本回执，请刷新后核对。");
      return "已切换到 v" + request.source_version + "，保留了旧版。可先查看版本变化，再决定是否精读。";
    },
  };
}

function readingAssistant() {
  const Assistant = loadPluginClass("PaperFlowReadingAssistant", "src/reading-assistant.js");
  if (!Assistant) throw Error("无法加载精读助手，请重载 PaperFlow。");
  return new Assistant({
    workflow: () => readingFor(),
    isMac: Zotero.isMac,
    addon: async () => {
      const { AddonManager } = ChromeUtils.importESModule("resource://gre/modules/AddonManager.sys.mjs");
      const addon = await AddonManager.getAddonByID("zoterogpt@polygon.org");
      return addon?.isActive ? addon.version : "";
    },
    archiving: () => !!stopReaderDiscussions && readerStatusClient === coreClient && readerWindow === Zotero.getMainWindow?.(),
    identity: (api, id, win) => readerPaperIdentity(api, id, win),
  });
}

async function copySupplement(target) {
  const flow = currentReading();
  await flow.selection(target);
  const state = await flow.workspace(target);
  const report = state.reading_status?.review;
  const entry = (target.kind === "coverage" ? report?.coverage : report?.supplements)?.[target.index];
  if (!entry?.question || entry.question !== target.question || state.paper.web_result_sha256 !== target.result)
    throw Error("精读结果已变化，请刷新后选择补充问题。");
  await flow.selection(target);
  await copyGptPrompt(entry.question);
  return "已复制补充问题。请在原会话中核对图片或附上原文再提问。";
}

async function openReadingNote(target) {
  const flow = currentReading();
  await flow.selection(target);
  const state = await flow.workspace(target);
  const vault = installedVaultRecord()?.vault;
  const note = (target.previous ? state.reading_status?.version_comparison?.previous_note_path :
    state.paper?.note_path) || "";
  const parts = note.split("/");
  if (!vault || !/\.md$/i.test(note) || parts.some(part => !part || part === "." || part === ".." || /[\\:\0]/.test(part)))
    throw Error("无法确认本篇论文在当前 Vault 中的笔记位置。");
  const file = Zotero.File.pathToFile(vault);
  for (const part of parts) {
    file.append(part);
    if (!file.exists() || file.isSymlink()) throw Error("笔记不存在或路径指向了其他位置。");
  }
  if (!file.isFile()) throw Error("未找到本篇的论文笔记。");
  await flow.selection(target);
  await Zotero.launchURL("obsidian://open?path=" + encodeURIComponent(file.path));
  return target.previous ? "已请求 Obsidian 打开上一版精读。" : "已请求 Obsidian 打开本篇论文笔记。";
}

async function prepareGptPro(provider = gptProvider()) {
  checkGptProvider(provider);
  const Api = loadZoteroApi();
  if (!Api) throw new Error("当前 Zotero 无法读取论文条目。");
  const api = new Api(Zotero);
  const { win, tabID, item, attachment, reader } = await api.currentReplyContext();
  if (item?.deleted || !item?.isRegularItem?.()) throw new Error("请打开论文 PDF，或在文库中选中一篇论文。");
  if (attachment && (attachment.deleted || !attachment.isPDFAttachment?.())) {
    throw new Error("请选中论文条目或它的 PDF 附件。");
  }
  if (!coreClient) coreClient = configuredCore();
  if (!coreClient) throw new Error("请连接论文库的 Core。");
  const client = coreClient;
  const { snapshot, status, sha256, attachmentID, sourceVersion } =
    await stageZoteroPaper(api, item, client, attachment?.id, { linkReader: true });
  if (!sha256 || !attachmentID) throw new Error("没有可用的本地 PDF，请先添加或下载附件。");
  if (status === "manual-review") throw new Error("Zotero PDF 与论文库的版本不同，请先核对。");
  const current = await api.currentReplyContext();
  if (client !== coreClient || current.win !== win || current.tabID !== tabID ||
      current.item?.id !== item.id || current.attachment?.id !== attachment?.id) {
    throw new Error("当前论文已切换，请在目标论文上重新准备。");
  }
  const activePdf = () => Zotero.getMainWindow() === win &&
    Zotero.Reader?.getByTabID?.(win.Zotero_Tabs?.selectedID)?.itemID === attachmentID;
  if (!reader) {
    try {
      const opened = await Zotero.Reader.open(attachmentID);
      if (opened === false || opened === null || !activePdf()) throw Error();
    } catch (_) {
      throw new Error("无法打开本篇 PDF。请在 Zotero Reader 中打开它后重试。");
    }
  }
  if (!activePdf() || client !== coreClient) throw new Error("当前 PDF 或论文库已切换，请重新准备。");
  const packet = await client.prepareGptPro(snapshot.paper_uid, provider, sha256);
  verifiedGptPrompt(packet, snapshot.paper_uid, provider, sha256, sourceVersion);
  const target = await api.currentReplyContext();
  if (!activePdf() || client !== coreClient || target.item?.id !== item.id || target.attachment?.id !== attachmentID ||
      target.item?.deleted || target.attachment?.deleted) {
    throw new Error("当前 PDF 或论文库已切换，请重新准备。");
  }
  checkGptProvider(provider);
  await copyGptPrompt(packet.prompt);
  prefSet(gptProviderPref, provider);
  return `已复制 ${snapshot.paper_uid} v${sourceVersion} 的精读提示词。请在右侧 GPT 确认已连接 ${gptServices[provider].name}，选择「PDF 全文」或手动附上本篇 PDF，再粘贴并发送。`;
}

async function analyzeSelectedItems() {
  if (!coreClient) coreClient = configuredCore();
  const Api = loadZoteroApi();
  if (!coreClient || !Api) {
    notify("PaperFlow：请先连接 Core，再从选中条目触发分析。");
    return;
  }
  const api = new Api(Zotero);
  const selected = api.selectedItems();
  if (!selected.length) {
    notify("PaperFlow：请先选择论文条目。");
    return;
  }
  let queued = 0;
  let skipped = 0;
  let pdfConflicts = 0;
  for (const item of selected) {
    try {
      const { snapshot, status, sha256 } = await stageZoteroPaper(api, item, coreClient);
      if (!sha256) { skipped += 1; continue; }
      if (status === "manual-review") { pdfConflicts += 1; continue; }
      const target = prefGet("extensions.paperflow-zotero.analysisTarget", "zotero");
      const job = await coreClient.enqueueAnalysis({
        paper_uid: snapshot.paper_uid,
        zotero_item_key: String(item.key || ""),
        trigger: "zotero-manual",
        analysis_profile: prefGet("extensions.paperflow-zotero.analysisProfile", "full_analysis"),
        target,
        source_content_hash: sha256,
      });
      if (!job?.job_id) throw new Error("Core 未返回分析任务 ID");
      if (["zotero", "both"].includes(target)) {
        scheduleProjectionJob(String(item.key || ""), job.job_id, { notifyOnComplete: true });
      }
      queued += 1;
    } catch (error) {
      skipped += 1;
      Zotero.debug?.(`PaperFlow analysis enqueue failed: ${error}`);
    }
  }
  const results = [`已排队 ${queued} 篇`];
  if (pdfConflicts) results.push(`${pdfConflicts} 篇 PDF 与 Core 版本不同，待审核`);
  if (skipped) results.push(`${skipped} 篇未能验证或排队`);
  notify(`PaperFlow 导入并分析：${results.join("，")}。`);
}

async function archiveReaderReply(client, uid, content, acceptedProvider, manual = false) {
  const flow = readingWorkflow?.client === client ? readingWorkflow : null;
  const finish = flow?.beginArchive?.(uid);
  try {
    const receipt = await client.importCopiedReply(uid, content, acceptedProvider);
    if (receipt?.paper_uid !== uid) throw Error("Core 未返回本篇论文的保存回执。");
    if (manual && flow && flow === readingWorkflow && client === coreClient && !receipt.discussion_id) {
      try { await flow.manualSaved(receipt); }
      catch (error) { Zotero.debug?.("PaperFlow 手动回执核对失败 · " + error.message); }
    }
    return receipt;
  } finally { finish?.(); }
}

async function saveCopiedGptProReply(snapshot, acceptedProvider) {
  try {
    const Api = loadZoteroApi();
    const api = new Api(Zotero);
    const uid = await api.ensurePaperUid(await api.currentReplyPaper());
    if (snapshot && snapshot.uid !== uid) {
      return {
        message: `请先回到 ${snapshot.uid}，再继续保存这份回复。`,
        label: "重试这份回复", resume: () => saveCopiedGptProReply(snapshot, acceptedProvider),
      };
    }
    if (!uid) throw new Error("请打开论文 PDF，或在文库中选中一篇论文。");
    if (!snapshot) {
      const content = Zotero.Utilities.Internal.getClipboard("text/plain");
      if (!content) throw new Error("请先在 GPT Pro 中复制完整回复。");
      if (new TextEncoder().encode(content).length > 4 * 1024 * 1024) throw new Error("回复超过 4 MiB，请只复制这一轮的 JSON。");
      snapshot = { uid, content };
    }
    if (!coreClient) coreClient = configuredCore();
    if (!coreClient) throw new Error("请连接当前 Vault 的 Core。");
    const receipt = await archiveReaderReply(coreClient, uid, snapshot.content, acceptedProvider, true);
    return { message: (receipt.discussion_reused || receipt.analysis_reused)
      ? "这份回复已在 Vault 中。" : `已保存到 Vault · ${uid}` };
  } catch (error) {
    const detail = error.receipt;
    if (detail?.status === "handoff-mismatch") {
      return {
        message: `最近准备的是 ${detail.expected_paper} · ${detail.expected_provider}。这份回复来自 ${snapshot.uid} · ${detail.provider}。`,
        label: "按回包来源保存", resume: () => saveCopiedGptProReply(snapshot, detail.provider),
      };
    }
    if (snapshot && (!coreClient || detail?.status === "workspace-busy" || error.coreUnreachable || error.needsPairing)) {
      return {
        message: detail?.status === "workspace-busy"
          ? "Vault 仍在写入其他内容。本次回复已暂存在当前面板。" : "请连接当前 Vault 的 Core，再重试这份回复。",
        label: "重试这份回复", resume: () => saveCopiedGptProReply(snapshot, acceptedProvider),
      };
    }
    return { message: `保存未完成 · ${error.message || error}` };
  }
}

async function attachSelectedAiMarkdown() {
  if (!coreClient) coreClient = configuredCore();
  const Api = loadZoteroApi();
  if (!coreClient || !Api) { notify("PaperFlow：请先连接 Core，再附加 AI Markdown。"); return; }
  const api = new Api(Zotero);
  const selected = api.selectedItems();
  if (!selected.length) { notify("PaperFlow：请先选择一篇论文条目。"); return; }
  let created = 0;
  let current = 0;
  const failed = [];
  for (const item of selected.slice(0, 20)) {
    try {
      const paperUid = await api.ensurePaperUid(item);
      if (!paperUid) throw new Error("无法确定论文条目标识");
      const rendered = await coreClient.aiMarkdown(paperUid, String(item.key || ""));
      if (!rendered?.content) throw new Error("Core 未返回 AI Markdown");
      const result = await api.attachAiMarkdown(item, rendered.content, { filename: rendered.filename, sha256: rendered.content_sha256 });
      if (result.status === "up-to-date") current += 1; else created += 1;
    } catch (error) {
      failed.push(`${item.key}：${error.message || error}`);
      Zotero.debug?.(`PaperFlow AI Markdown attachment failed: ${error}`);
    }
  }
  const summary = [`已新增 ${created} 个附件`, `${current} 个已是最新`];
  if (failed.length) summary.push(`${failed.length} 个失败（${failed[0]}）`);
  if (selected.length > 20) summary.push(`剩余 ${selected.length - 20} 篇可分批处理`);
  notify(`PaperFlow AI Markdown：${summary.join("，")}。`);
}

function loadZoteroReader() {
  return loadPluginClass("PaperFlowReaderIntegration", "src/reader.js");
}

function loadControlCenter() {
  return loadPluginClass("PaperFlowControlCenter", "src/control-center.js");
}

function openControlCenter() {
  if (!controlCenter) {
    const Center = loadControlCenter();
    if (!Center) { notify("PaperFlow：当前 Zotero 版本不支持控制中心。"); return false; }
    controlCenter = new Center(Zotero, {
      clientProvider: () => { if (!coreClient) coreClient = configuredCore(); return coreClient; },
      reader: readerIntegration,
      notify,
      actions: {
        configureCore,
        importPaper: importPaperFromCore,
        analyze: analyzeSelectedItems,
        prepareGptPro,
        gptProvider,
        readingQueue: () => readingFor()?.snapshot() || { mode: "off", canSend: false, jobs: [] },
        setReadingMode: request => currentReading().setMode(request),
        manageReadingQueue: request => currentReading().manage(request),
        startReading: target => currentReading().start(target),
        viewReading: target => currentReading().view(target),
        continueReading: target => currentReading().navigate(target),
        openReviewPage: target => currentReading().navigate(target, true),
        newPaperVersion, prepareVersionChange, copySupplement,
        readingBoard: () => loadPluginClass("PaperFlowReadingBoard", "src/reading-board.js"),
        readingIdentity: item => {
          const api = new (loadZoteroApi())(Zotero);
          return { uid: api.paperUid(item), version: api.explicitPaperVersion(item) };
        },
        inspectReading: target => readingAssistant().inspect(target),
        openReadingSidebar: target => readingAssistant().reveal(target),
        planReadingAction: target => readingAssistant().plan(target),
        openObsidian: installedVaultRecord()?.vault ? openReadingNote : null,
        attachAiMarkdown: attachSelectedAiMarkdown,
        saveCopiedReply: saveCopiedGptProReply,
        readerDiscussionStatus,
        syncSubscriptions,
        subscriptionInbox: () => subscriptionInboxAction({ importPaper: false }),
        communityPreview: () => previewCommunitySelected({ publish: false }),
      },
    });
  }
  try {
    if (!controlCenter.open()) {
      notify("PaperFlow 控制中心：Zotero 主窗口尚未就绪。");
      return false;
    }
    return true;
  } catch (error) {
    try { Zotero.debug?.(`PaperFlow control center failed: ${error?.stack || error}`); } catch (_debugError) {}
    notify(`PaperFlow 控制中心：打开失败：${error?.message || error}`);
    return false;
  }
}

async function openGptProReading(item) {
  try {
    if (item) {
      const Api = loadZoteroApi();
      const context = await new Api(Zotero).currentReplyContext();
      if (!item.id || (context.item?.id !== item.id && context.attachment?.id !== item.id)) {
        throw new Error("当前条目已切换，请在目标论文上重新准备。");
      }
    }
    // Share the center's in-flight and unsaved-reply guards with both shortcuts.
    if (openControlCenter()) await controlCenter.showAnalysis(
      readingFor()?.canSend() ? { start: true } : { prepare: true }
    );
  } catch (error) {
    notify(`PaperFlow 精读准备未完成 · ${error.message || error}`);
  }
}

async function syncSubscriptions() {
  if (!coreClient) coreClient = configuredCore();
  if (!coreClient) {
    notify("PaperFlow：请先连接 Core，再同步订阅。");
    return;
  }
  try {
    const result = await coreClient.syncSubscriptions({ trigger: "zotero-menu" });
    notify(`PaperFlow 订阅：${result.status === "queued" ? "已排队" : result.status || "已提交"}`);
  } catch (error) {
    notify(`PaperFlow 订阅：${error.message || error}`);
  }
}

async function buildCommunityContribution(api, annotation) {
  const annotationPayload = await api.annotationPayload(String(annotation.key || annotation.id || ""));
  if (!annotationPayload || !annotationPayload.paper_uid) {
    throw new Error("选中的条目不是可发布的 Zotero 标注，或缺少论文身份");
  }
  const creator = prefGet("extensions.paperflow-zotero.communityCreator", "reader");
  const license = prefGet("extensions.paperflow-zotero.communityLicense", "CC-BY-4.0");
  if (!/^[A-Za-z0-9-]{1,39}$/.test(creator)) throw new Error("社区发布者标识无效，请在 Zotero 偏好中设置 ASCII 标识");
  if (!license) throw new Error("社区许可证不能为空");
  const body = String(annotationPayload.comment || annotationPayload.text || "").trim();
  if (!body) throw new Error("标注没有可公开的文本或评论");
  let pdfSha256 = "";
  try {
    const status = await coreClient.itemStatus(annotationPayload.parent_item_key);
    const attachments = status?.mapping?.zotero?.attachments || [];
    pdfSha256 = String(attachments.find((item) => item && /^[a-f0-9]{64}$/i.test(String(item.sha256 || "")))?.sha256 || "").toLowerCase();
  } catch (_error) {}
  const page = Number.parseInt(String(annotationPayload.page || ""), 10);
  const anchor = pdfSha256 && Number.isInteger(page) && page > 0
    ? { pdf_version: 1, pdf_sha256: pdfSha256, page, exact_quote: String(annotationPayload.text || "").slice(0, 500) }
    : null;
  return {
    paper_uid: annotationPayload.paper_uid,
    contribution: {
      contribution_id: `zotero-${annotationPayload.annotation_id}`,
      paper_uid: annotationPayload.paper_uid,
      kind: annotationPayload.comment ? "passage-comment" : "highlight",
      body,
      tags: Array.isArray(annotationPayload.tags) ? annotationPayload.tags : [],
      anchor,
      created_at: annotationPayload.created_at || new Date().toISOString(),
    },
    creator,
    license,
  };
}

async function subscriptionInboxAction({ importPaper = false } = {}) {
  if (!coreClient) coreClient = configuredCore();
  const Api = loadZoteroApi();
  if (!coreClient || !Api) {
    notify("PaperFlow：请先连接 Core，再查看订阅 Inbox。");
    return;
  }
  try {
    const inbox = await coreClient.subscriptionInbox({ status: "pending-confirmation", limit: 100 });
    const items = Array.isArray(inbox?.items) ? inbox.items : [];
    if (!items.length) {
      notify("PaperFlow 订阅 Inbox：当前没有待确认论文。");
      return;
    }
    const first = items[0];
    const listed = items.slice(0, 8).map((item) => `${item.paper_uid}: ${item.title || "未命名"}`).join("\n");
    const selectedUid = items.length === 1
      ? String(first.paper_uid)
      : promptValue("PaperFlow 订阅 Inbox", `待确认 ${items.length} 篇，请输入 paper_uid：\n${listed}`, String(first.paper_uid));
    if (!selectedUid) return;
    const selected = await coreClient.subscriptionInboxItem(selectedUid);
    if (!selected?.paper?.paper_uid) throw new Error("订阅 Inbox 返回的论文身份无效");
    if (!importPaper) {
      notify(`PaperFlow 订阅 Inbox：${selected.paper.paper_uid}；${selected.paper.paper_title || "未命名"}。再次选择“确认导入”才会写入 Zotero。`);
      return;
    }
    if (!confirmAction("PaperFlow 订阅导入", `将通过 Zotero 公开对象 API 创建/复用条目并加入 PaperFlow Collection：\n${selected.paper.paper_title || selected.paper.paper_uid}\n\n仅导入元数据，不自动下载 PDF。确认吗？`)) {
      notify("PaperFlow 订阅导入：已取消。");
      return;
    }
    const api = new Api(Zotero);
    const created = await api.createBibliographicItem(selected.paper, "PaperFlow");
    const item = created.item;
    await syncItemMapping(api, item, coreClient, selected.paper.paper_uid);
    await coreClient.subscriptionDecision({
      paper_uid: selected.paper.paper_uid,
      decision: "imported",
      item_key: String(item.key || ""),
    });
    notify(`PaperFlow 订阅导入：${created.status === "created" ? "已创建" : "已复用"} Zotero 条目并完成映射。`);
  } catch (error) {
    notify(`PaperFlow 订阅 Inbox：${error.message || error}`);
  }
}

async function previewCommunitySelected({ publish = false } = {}) {
  if (!coreClient) coreClient = configuredCore();
  const Api = loadZoteroApi();
  if (!coreClient || !Api) {
    notify("PaperFlow：请先连接 Core，再发布社区标注。");
    return;
  }
  const api = new Api(Zotero);
  const selected = api.selectedAnnotations();
  if (!selected.length) { notify("PaperFlow：请先在 Zotero 中选择一个标注条目。"); return; }
  try {
    const request = await buildCommunityContribution(api, selected[0]);
    const plan = await coreClient.communityPlan({
      paper_uid: request.paper_uid,
      contribution: request.contribution,
      creator: request.creator,
      license: request.license,
      trigger: "zotero-menu",
    });
    if (!publish) {
      notify(`PaperFlow 社区发布：预览通过，${plan.contribution?.anchor ? "已验证 PDF 锚点" : "未找到可验证 PDF 哈希，使用无锚点快照"}；再次选择“确认发布”才会写入 outbox。`);
      return;
    }
    const accepted = confirmAction("PaperFlow 社区发布", "仅会写入本机 outbox，不会自动 push GitHub。确认发布选中的标注吗？");
    if (!accepted) { notify("PaperFlow 社区发布：已取消，没有写入 outbox。"); return; }
    const result = await coreClient.publishCommunity({
      paper_uid: request.paper_uid,
      contribution: request.contribution,
      creator: request.creator,
      license: request.license,
      confirm: true,
    });
    notify(`PaperFlow 社区发布：${result.status === "outbox-written" ? "已写入本机 outbox" : result.status || "已完成"}；不会自动 push GitHub。`);
  } catch (error) {
    notify(`PaperFlow 社区发布：${error.message || error}`);
  }
}

async function syncMigrationSnapshot() {
  if (!coreClient) coreClient = configuredCore();
  const Api = loadZoteroApi();
  if (!coreClient || !Api) {
    notify("PaperFlow：请先连接 Core，再同步 Zotero 身份/附件校验结果。");
    return;
  }
  try {
    const api = new Api(Zotero);
    const snapshot = await api.migrationSnapshot();
    const eligible = (snapshot.items || []).filter((item) => item.paper_uid && item.item_key);
    if (!eligible.length) {
      notify("PaperFlow：当前没有可同步的论文身份。");
      return;
    }
    snapshot.items = eligible;
    const result = await coreClient.migrationResults(snapshot);
    notify(`PaperFlow 映射：已接收 ${result.mappings?.length || 0} 项${result.rejected?.length ? `，拒绝 ${result.rejected.length} 项` : ""}`);
  } catch (error) {
    notify(`PaperFlow 映射同步失败：${error.message || error}`);
  }
}

const archiveReceiptPref = "extensions.paperflow-zotero.archiveReceipts";
const archiveIssues = new Map();
let archiveSummary = { state: "waiting", total: 0 };
let archiveBinding = "";
let readerHealth = { state: "waiting" };

function archiveHealth() {
  return {
    ...archiveSummary, issueCount: archiveIssues.size,
    issues: Array.from(archiveIssues, ([uid, entry]) => ({ uid, issue: entry.issue })).slice(0, 20),
    reader: { ...readerHealth },
  };
}

function archiveReceipts(id) {
  const value = JSON.parse(prefGet(archiveReceiptPref, "{}"));
  if (value?.id !== id) return { id, papers: {} };
  if (!value.papers || typeof value.papers !== "object" || Array.isArray(value.papers)) {
    throw Error("请检查本机归档回执。");
  }
  return value;
}

function archiveCheck(valid, issue) {
  if (!valid) throw Object.assign(new Error(issue), { archiveIssue: issue });
}

function archiveProblem(uid, error) {
  const issue = error?.archiveIssue || "同步未完成，请检查 Core 连接及附件";
  archiveIssues.set(uid, { issue, at: Date.now() });
  return issue;
}

async function inspectExisting(client, api, uid, source, old) {
  const key = old.key || source.mapped_item;
  archiveCheck(key && (!source.mapped_item || key === source.mapped_item), "已有条目与映射不一致");
  const item = await api.archiveItem(key);
  archiveCheck(item && !item.deleted && api.paperUid(item) === uid, "原条目已移除或身份变动，未自动新建");
  archiveCheck(api.inCollection(item, "PaperFlow"), "已移出 PaperFlow 分类，未自动加回");
  const status = await client.itemStatus(item.key);
  const mapping = status?.mapping;
  const zotero = mapping?.zotero;
  archiveCheck(status?.linked && mapping.paper_uid === uid && zotero?.item_key === item.key &&
    String(zotero.library_id) === String(item.libraryID), "请核对条目与文库映射");
  const actual = await api.archiveDigests(item);
  const recorded = zotero.attachments || [];
  const check = (kind, hash) => {
    const found = actual.filter(a => a.kind === kind && a.sha256 === hash);
    archiveCheck(found.length === 1, found.length > 1 ? "有重复附件，请人工复核" :
      (kind === "pdf" ? "PDF 缺失、变动或尚未下载" : "Markdown 缺失、已编辑或尚未下载"));
    archiveCheck(recorded.some(a => (a.key || a.item_key) === found[0].key && a.sha256 === hash),
      "附件与记录不一致，请核对映射");
  };
  check("pdf", old.pdf || source.pdf_sha256);
  if (old.markdown) check("markdown", old.markdown);
  else {
    // A fresh profile may have no local receipt. Never assume a vanished
    // managed document can be recreated simply because the receipt is absent.
    for (const file of recorded) {
      if (file.sha256 && (file.content_type === "text/markdown" || /\.md$/i.test(file.filename || ""))) {
        check("markdown", file.sha256);
      }
    }
  }
  return item;
}

async function auditArchive(uid, client = coreClient, api) {
  if (!uid) {
    const Api = loadZoteroApi();
    api ??= new Api(Zotero);
    const selected = api.selectedItems();
    if (selected.length === 1) uid = api.paperUid(selected[0].parentItem || selected[0]);
  }
  if (!uid) return { ok: false, issue: "请选中一篇论文，或输入完整论文编号。" };
  try {
    archiveCheck(client, "请先连接本机 Core");
    const state = await client.readpaperSync(uid);
    const source = state.papers?.[uid];
    archiveCheck(state.enabled && source, "此论文尚未纳入自动同步，或同步已停用");
    archiveCheck(source.source_integrity === "verified", "本机原文或阅读资料未通过核验，请检查文件和 Core 版本");
    const old = archiveReceipts(state.id).papers[uid];
    archiveCheck(old?.markdown && old.pdf === source.pdf_sha256, "缺少本版回执，请等待自动同步后再核对");
    if (!api) api = new (loadZoteroApi())(Zotero);
    await inspectExisting(client, api, uid, source, old);
    archiveCheck(old.revision === source.projection_revision, "阅读资料已更新，请等待同步");
    archiveIssues.delete(uid);
    return { ok: true, uid, figures: source.resources?.figures?.length || 0,
      notes: source.resources?.reading_notes?.length || 0 };
  } catch (error) {
    return { ok: false, issue: error.archiveIssue || "无法完成复核，请检查论文编号及连接。" };
  }
}

async function syncArchivePapers(client, api, active = () => true) {
  const state = await client.readpaperSync();
  if (!active()) return;
  const papers = Object.entries(state.enabled ? state.papers || {} : {});
  if (archiveBinding !== state.id || !state.enabled) archiveIssues.clear();
  archiveBinding = state.id;
  for (const uid of archiveIssues.keys()) if (!state.papers?.[uid]) archiveIssues.delete(uid);
  archiveSummary = { state: state.enabled ? "running" : "disabled", total: papers.length,
    paused: state.paused || 0, errors: state.errors || 0, sourceCheckedAt: state.checked_at };
  if (!state.enabled) return;
  const receipts = archiveReceipts(state.id);
  let auditBudget = 1;
  for (const [uid, source] of papers) {
    if (!active()) break;
    try {
      const old = receipts.papers[uid] || {};
      const revision = source.projection_revision;
      archiveCheck(!source.source_integrity || source.source_integrity === "present", "本机原文或阅读资料待核对");
      const unchanged = revision && old.key && old.markdown && old.pdf === source.pdf_sha256 &&
        old.revision === revision && (!source.mapped_item || source.mapped_item === old.key);
      if (unchanged) {
        // Rotate through overdue items instead of hashing the library on every tick.
        const due = archiveIssues.has(uid)
          ? Date.now() - archiveIssues.get(uid).at > 15 * 60_000
          : Date.now() - (old.checkedAt || 0) > 24 * 60 * 60_000;
        if (!due || !auditBudget) continue;
        auditBudget--;
        const result = await auditArchive(uid, client, api);
        if (!active()) return;
        archiveCheck(result.ok, result.issue);
        old.checkedAt = Date.now();
        prefSet(archiveReceiptPref, JSON.stringify(receipts));
        continue;
      }
      let item, access;
      if (revision && (old.key || source.mapped_item)) {
        item = await inspectExisting(client, api, uid, source, old);
      } else if (old.key) {
        item = await api.findItemByKey(old.key);
        archiveCheck(item && !item.deleted && api.paperUid(item) === uid, "原条目已移除或身份变动，未自动新建");
      }
      if (!item || (old.pdf && old.pdf !== source.pdf_sha256)) {
        const { paper } = await client.getPaper(uid);
        if (paper?.paper_uid !== uid) throw new Error("Core paper identity changed");
        const pdf = await client.paperPdf(uid);
        if (pdf.sha256 !== source.pdf_sha256) throw new Error("Core PDF differs from archive");
        if (!active()) break;
        archiveWrites.add(uid);
        if (!item) item = (await api.createBibliographicItem(paper, "PaperFlow")).item;
        if (api.paperUid(item) !== uid) throw new Error("Zotero paper identity differs from archive");
        access = await mappingAccess(client, item, uid);
        if (!active()) break;
        await api.attachStoredPdf(item, pdf.bytes, { filename: pdf.filename, sha256: pdf.sha256 });
      }
      const rendered = await client.aiMarkdown(uid, item.key);
      if (!rendered.content || !rendered.content_sha256 || rendered.paper_uid !== uid) {
        throw new Error("Missing Markdown for archive paper");
      }
      if (!active()) break;
      if (!(old.key === item.key && old.pdf === source.pdf_sha256 && old.markdown === rendered.content_sha256)) {
        access ??= await mappingAccess(client, item, uid);
        if (!active()) break;
        archiveWrites.add(uid);
        await api.attachAiMarkdown(item, rendered.content, { filename: rendered.filename, sha256: rendered.content_sha256 });
        await syncItemMapping(api, item, client, uid, { access });
      } else if (!revision) continue;
      receipts.papers[uid] = { key: item.key, pdf: source.pdf_sha256, markdown: rendered.content_sha256,
        ...(revision ? { revision, checkedAt: Date.now() } : {}) };
      prefSet(archiveReceiptPref, JSON.stringify(receipts));
      archiveIssues.delete(uid);
    } catch (error) {
      const issue = archiveProblem(uid, error);
      Zotero.debug?.(`PaperFlow ReadPaper sync (${uid}): ${issue}`);
    } finally {
      archiveWrites.delete(uid);
    }
  }
  if (active()) archiveSummary = { ...archiveSummary, state: "checked", checkedAt: Date.now() };
}

function startArchivePolling() {
  const timers = typeof setTimeout === "function" && typeof clearTimeout === "function"
    ? { setTimeout, clearTimeout }
    : globalThis.ChromeUtils?.importESModule?.("resource://gre/modules/Timer.sys.mjs");
  if (!timers?.setTimeout) return;
  let timer;
  cancelArchiveTimer = () => timers.clearTimeout(timer);
  const generation = ++archiveGeneration;
  const active = () => generation === archiveGeneration;
  const poll = async () => {
    if (!active()) return;
    try {
      const client = coreClient;
      if (client && (client.localSession || client.token || client.pairingSecret)) {
        const Api = loadZoteroApi();
        if (Api) await syncArchivePapers(client, new Api(Zotero), () => active() && client === coreClient);
      }
    } catch (error) {
      archiveSummary = { ...archiveSummary, state: "error" };
      Zotero.debug?.("PaperFlow ReadPaper Core or receipts unavailable");
    } finally {
      if (active()) timer = timers.setTimeout(poll, 60_000);
    }
  };
  timer = timers.setTimeout(poll, 5_000);
}

function readerDiscussionStatus(uid) {
  return readerStatusClient === coreClient ? readerStatuses.get(uid) || "" : "";
}

function startReaderDiscussions(win = Zotero.getMainWindow?.()) {
  if (stopReaderDiscussions) return;
  if (!win?.setTimeout) return;
  const Discussions = loadPluginClass("PaperFlowReaderDiscussions", "src/reader-discussions.js");
  if (!Discussions) return;
  const pref = "extensions.paperflow-zotero.readerDiscussionCursor";
  const path = PathUtils.join(Zotero.DataDirectory.dir, "zoterogpt", "chat-history.sqlite");
  readerWindow = win;
  const started = Date.now();
  let timer, consumer, binding, currentClient, fingerprint, closed = false;
  let refreshNeeded = false;
  const update = (uid, message, saved = false) => {
    if (closed || !uid || currentClient !== coreClient) return;
    if (!saved && readerStatuses.get(uid) === message) return;
    readerStatuses.set(uid, message);
    refreshNeeded = true;
  };
  const poll = async () => {
    let db;
    try {
      const client = coreClient || (coreClient = configuredCore());
      if (!client || !(client.localSession || client.token || client.pairingSecret)) return;
      const destination = installedVaultRecord()?.vault || client.pairingId || client.baseUrl;
      if (!consumer || binding !== destination || currentClient !== client) {
        if (consumer) consumer.active = false;
        binding = destination;
        fingerprint = null;
        currentClient = client;
        readerStatusClient = client;
        readerHealth = { state: "waiting" };
        refreshNeeded = readerStatuses.size > 0;
        readerStatuses.clear();
        let state = JSON.parse(prefGet(pref, "null") || "null");
        if (state?.binding !== binding) {
          state = { binding, since: started, conversations: {} };
          prefSet(pref, JSON.stringify(state));
        }
        const api = new (loadZoteroApi())(Zotero);
        const Threads = loadPluginClass("PaperFlowReaderThreads", "src/reader-threads.js");
        if (!Threads) throw Error("无法加载 PaperFlow 论文会话检查");
        consumer = new Discussions({
          threads: new Threads(async (library, key, parentKey) => {
            const paper = await api.readerPaper(library, key, parentKey);
            return paper ? api.paperUid(paper.parent) : "";
          }),
          pendingRoute: (uid, packet, askedAt) => macReaderRouter?.pendingTurn(uid, packet, askedAt),
          state, checkpoint: value => prefSet(pref, JSON.stringify(value)),
          report: (error, uid) => {
            const message = String(error.message || error);
            update(uid, message);
            Zotero.debug?.("PaperFlow Reader: " + message);
          },
          resolve: async (library, key, parentKey) => {
            const paper = await api.readerPaper(library, key, parentKey);
            return paper && { ...paper, paper_uid: api.paperUid(paper.parent) };
          },
          stage: async ({ attachment, parent }) => {
            const file = await attachment.getFilePathAsync();
            if (!file) throw Error("PDF 尚未下载");
            const before = await IOUtils.stat(file);
            const result = await stageZoteroPaper(api, parent, client, attachment.id, { linkReader: true });
            const after = await IOUtils.stat(file);
            if (before.lastModified !== after.lastModified || before.size !== after.size) throw Error("PDF 正在变化");
            return { ...result, modified: after.lastModified };
          },
          save: async (packet, askedAt) => {
            const receipt = await archiveReaderReply(client, packet.paper_uid, JSON.stringify(packet), packet.provider);
            const discussion = packet.protocol === "paperflow.discussion.v1";
            if (receipt?.paper_uid !== packet.paper_uid ||
                (discussion ? !receipt.discussion_id : typeof receipt.analysis_reused !== "boolean")) {
              throw Error("Core 未返回本篇论文的保存回执。");
            }
            if (!closed && client === coreClient) readerHealth.lastSaved = Date.now();
            update(packet.paper_uid, discussion ? "已归档追问" : "已保存整篇分析", true);
            if (!discussion && !receipt.analysis_reused && !closed && readingWorkflow?.client === client) {
              try { await readingWorkflow.saved(packet, askedAt); }
              catch (error) { Zotero.debug?.("PaperFlow 回执核对失败 · " + error.message); }
            }
            return receipt;
          },
        });
      }
      if (!(await IOUtils.exists(path))) {
        readerHealth = { ...readerHealth, state: "missing", checkedAt: Date.now() };
        fingerprint = null;
        return;
      }
      const stamp = async file => {
        const stat = await IOUtils.stat(file);
        return String(stat.lastModified) + "/" + stat.size;
      };
      const wal = path + "-wal";
      const revision = await stamp(path) + ":" + ((await IOUtils.exists(wal)) ? await stamp(wal) : "");
      if (revision === fingerprint) return;
      const { Sqlite } = win.ChromeUtils.importESModule("resource://gre/modules/Sqlite.sys.mjs");
      db = await Sqlite.openConnection({ path, readOnly: true });
      if (closed || client !== coreClient) return;
      try { await consumer.checkSchema?.(db); }
      catch (_error) {
        readerHealth = { ...readerHealth, state: "incompatible", checkedAt: Date.now() };
        return;
      }
      const complete = await consumer.scan(db);
      if (closed || client !== coreClient) return;
      if (complete) fingerprint = revision;
      readerHealth = { ...readerHealth, state: complete ? "ready" : "partial", checkedAt: Date.now() };
    } catch (_error) {
      fingerprint = null;
      readerHealth = { ...readerHealth, state: "unavailable", checkedAt: Date.now() };
      Zotero.debug?.("PaperFlow Reader: automatic history check unavailable");
    } finally {
      try { if (db) await db.close(); }
      finally {
        if (!closed) timer = win.setTimeout(poll, 4000);
        // Refresh once per batch after releasing the read-only history DB.
        const root = controlCenter?.root;
        if (refreshNeeded && !closed && root?.isConnected && !root.hidden) {
          controlCenter.refresh().catch(error => Zotero.debug?.("PaperFlow Reader: " + error));
        }
        refreshNeeded = false;
      }
    }
  };
  timer = win.setTimeout(poll, 0);
  stopReaderDiscussions = () => {
    closed = true;
    readerStatuses.clear();
    readerStatusClient = null;
    if (consumer) consumer.active = false;
    win.clearTimeout(timer);
  };
}

async function importPaperFromCore() {
  if (!coreClient) coreClient = configuredCore();
  const Api = loadZoteroApi();
  if (!coreClient || !Api) {
    notify("PaperFlow：请先连接 Core，再从 PaperFlow 导入论文。");
    return;
  }
  const paperUid = promptValue(
    "PaperFlow 导入论文",
    "请输入 PaperFlow paper_uid（例如 arxiv:2504.16054）：",
    ""
  );
  if (!paperUid) return;
  try {
    const result = await coreClient.getPaper(paperUid);
    const paper = result?.paper;
    if (!result?.ok || !paper?.paper_uid || !paper?.paper_title) {
      throw new Error("Core 中未找到可导入的 canonical paper");
    }
    const accepted = confirmAction(
      "PaperFlow 导入论文",
      `将通过 Zotero 公开对象 API 创建或复用条目、加入 PaperFlow Collection，并导入 Core 中经过校验的 PDF：\n${paper.paper_title}\n\n不会修改主库之外的文件，也不会删除原 PDF。确认吗？`
    );
    if (!accepted) {
      notify("PaperFlow 导入论文：已取消。");
      return;
    }
    const api = new Api(Zotero);
    const created = await api.createBibliographicItem(paper, "PaperFlow");
    const downloaded = await coreClient.paperPdf(paper.paper_uid);
    const attached = await api.attachStoredPdf(created.item, downloaded.bytes, {
      filename: downloaded.filename,
      sha256: downloaded.sha256,
    });
    const migration = await syncItemMapping(api, created.item, coreClient, paper.paper_uid);
    const pipeline = await publishZoteroEvent(
      String(created.item?.key || ""),
      {
        collectionName: "PaperFlow",
        analysisProfile: prefGet(
          "extensions.paperflow-zotero.analysisProfile",
          "full_analysis"
        ),
        notifyOnComplete: true,
      }
    );
    try {
      const win = Zotero.getMainWindow?.();
      if (created.item?.id && win?.ZoteroPane?.selectItem) {
        await win.ZoteroPane.selectItem(created.item.id);
      }
    } catch (_error) {}
    notify(
      `PaperFlow 导入论文：条目${created.status === "created" ? "已创建" : "已复用"}，` +
      `PDF ${attached.status === "up-to-date" ? "已存在" : "已导入"}，` +
      (migration ? "已同步映射，" : "已沿用现有关联，") +
      `${pipeline?.pipeline?.reuse_analysis ? "已复用既有分析并开始双端呈现" : "分析已进入事件流水线"}。`
    );
  } catch (error) {
    notify(`PaperFlow 导入论文失败：${error.message || error}`);
  }
}

function addMenuItem() {
  if (typeof Zotero === "undefined" || !Zotero.getMainWindow) return;
  const win = Zotero.getMainWindow();
  if (!win || !win.document) return;
  const menu = win.document.getElementById("zotero-itemmenu");
  if (!menu || menuItem) return;
  menuItem = win.document.createXULElement
    ? win.document.createXULElement("menuitem")
    : win.document.createElement("menuitem");
  menuItem.id = "paperflow-zotero-status";
  menuItem.setAttribute("label", "PaperFlow：查看状态");
  menuItem.addEventListener("command", coreStatus);
  menu.appendChild(menuItem);
  collectionMenuItem = win.document.createXULElement
    ? win.document.createXULElement("menuitem")
    : win.document.createElement("menuitem");
  collectionMenuItem.id = "paperflow-zotero-ensure-collection";
  collectionMenuItem.setAttribute("label", "PaperFlow：创建/复用 Collection");
  collectionMenuItem.addEventListener("command", ensurePaperFlowCollection);
  menu.appendChild(collectionMenuItem);
  migrateMenuItem = win.document.createXULElement
    ? win.document.createXULElement("menuitem")
    : win.document.createElement("menuitem");
  migrateMenuItem.id = "paperflow-zotero-add-selection";
  migrateMenuItem.setAttribute("label", "PaperFlow：将选中论文加入 Collection");
  migrateMenuItem.addEventListener("command", addSelectedItemsToPaperFlow);
  menu.appendChild(migrateMenuItem);
  migrationSnapshotMenuItem = win.document.createXULElement
    ? win.document.createXULElement("menuitem")
    : win.document.createElement("menuitem");
  migrationSnapshotMenuItem.id = "paperflow-zotero-sync-migration-snapshot";
  migrationSnapshotMenuItem.setAttribute("label", "PaperFlow：同步身份与附件校验");
  migrationSnapshotMenuItem.addEventListener("command", syncMigrationSnapshot);
  menu.appendChild(migrationSnapshotMenuItem);
  annotationSyncMenuItem = win.document.createXULElement
    ? win.document.createXULElement("menuitem")
    : win.document.createElement("menuitem");
  annotationSyncMenuItem.id = "paperflow-zotero-sync-annotations";
  annotationSyncMenuItem.setAttribute("label", "PaperFlow：同步选中论文标注");
  annotationSyncMenuItem.addEventListener("command", syncSelectedAnnotations);
  menu.appendChild(annotationSyncMenuItem);
  importCorePaperMenuItem = win.document.createXULElement
    ? win.document.createXULElement("menuitem")
    : win.document.createElement("menuitem");
  importCorePaperMenuItem.id = "paperflow-zotero-import-core-paper";
  importCorePaperMenuItem.setAttribute("label", "PaperFlow：从 Core 导入论文及 PDF");
  importCorePaperMenuItem.addEventListener("command", importPaperFromCore);
  menu.appendChild(importCorePaperMenuItem);
  connectMenuItem = win.document.createXULElement
    ? win.document.createXULElement("menuitem")
    : win.document.createElement("menuitem");
  connectMenuItem.id = "paperflow-zotero-connect-core";
  connectMenuItem.setAttribute("label", "PaperFlow：连接 Core");
  connectMenuItem.addEventListener("command", configureCore);
  menu.appendChild(connectMenuItem);
  analyzeMenuItem = win.document.createXULElement
    ? win.document.createXULElement("menuitem")
    : win.document.createElement("menuitem");
  analyzeMenuItem.id = "paperflow-zotero-gpt-pro";
  analyzeMenuItem.setAttribute("label", "PaperFlow：GPT Pro 精读…");
  analyzeMenuItem.addEventListener("command", () => openGptProReading());
  menu.appendChild(analyzeMenuItem);
  markdownMenuItem = win.document.createXULElement
    ? win.document.createXULElement("menuitem")
    : win.document.createElement("menuitem");
  markdownMenuItem.id = "paperflow-zotero-attach-ai-markdown";
  markdownMenuItem.setAttribute("label", "PaperFlow：附加 AI Markdown");
  markdownMenuItem.addEventListener("command", attachSelectedAiMarkdown);
  menu.appendChild(markdownMenuItem);
  subscriptionMenuItem = win.document.createXULElement
    ? win.document.createXULElement("menuitem")
    : win.document.createElement("menuitem");
  subscriptionMenuItem.id = "paperflow-zotero-sync-subscriptions";
  subscriptionMenuItem.setAttribute("label", "PaperFlow：同步订阅预览");
  subscriptionMenuItem.addEventListener("command", syncSubscriptions);
  menu.appendChild(subscriptionMenuItem);
  subscriptionInboxMenuItem = win.document.createXULElement
    ? win.document.createXULElement("menuitem")
    : win.document.createElement("menuitem");
  subscriptionInboxMenuItem.id = "paperflow-zotero-subscription-inbox";
  subscriptionInboxMenuItem.setAttribute("label", "PaperFlow：查看订阅 Inbox");
  subscriptionInboxMenuItem.addEventListener("command", () => subscriptionInboxAction({ importPaper: false }));
  menu.appendChild(subscriptionInboxMenuItem);
  subscriptionImportMenuItem = win.document.createXULElement
    ? win.document.createXULElement("menuitem")
    : win.document.createElement("menuitem");
  subscriptionImportMenuItem.id = "paperflow-zotero-subscription-import";
  subscriptionImportMenuItem.setAttribute("label", "PaperFlow：确认导入订阅论文");
  subscriptionImportMenuItem.addEventListener("command", () => subscriptionInboxAction({ importPaper: true }));
  menu.appendChild(subscriptionImportMenuItem);
  communityMenuItem = win.document.createXULElement
    ? win.document.createXULElement("menuitem")
    : win.document.createElement("menuitem");
  communityMenuItem.id = "paperflow-zotero-community-preview";
  communityMenuItem.setAttribute("label", "PaperFlow：预览选中标注的社区发布");
  communityMenuItem.addEventListener("command", previewCommunitySelected);
  menu.appendChild(communityMenuItem);
  communityPublishMenuItem = win.document.createXULElement
    ? win.document.createXULElement("menuitem")
    : win.document.createElement("menuitem");
  communityPublishMenuItem.id = "paperflow-zotero-community-publish";
  communityPublishMenuItem.setAttribute("label", "PaperFlow：确认发布选中标注");
  communityPublishMenuItem.addEventListener("command", () => previewCommunitySelected({ publish: true }));
  menu.appendChild(communityPublishMenuItem);
  controlCenterMenuItem = win.document.createXULElement
    ? win.document.createXULElement("menuitem")
    : win.document.createElement("menuitem");
  controlCenterMenuItem.id = "paperflow-zotero-control-center";
  controlCenterMenuItem.setAttribute("label", "PaperFlow：打开控制中心");
  controlCenterMenuItem.addEventListener("command", openControlCenter);
  menu.appendChild(controlCenterMenuItem);
}

function removeMenuItem() {
  if (menuItem && menuItem.parentNode) menuItem.parentNode.removeChild(menuItem);
  if (collectionMenuItem && collectionMenuItem.parentNode) collectionMenuItem.parentNode.removeChild(collectionMenuItem);
  if (migrateMenuItem && migrateMenuItem.parentNode) migrateMenuItem.parentNode.removeChild(migrateMenuItem);
  if (migrationSnapshotMenuItem && migrationSnapshotMenuItem.parentNode) migrationSnapshotMenuItem.parentNode.removeChild(migrationSnapshotMenuItem);
  if (annotationSyncMenuItem && annotationSyncMenuItem.parentNode) annotationSyncMenuItem.parentNode.removeChild(annotationSyncMenuItem);
  if (importCorePaperMenuItem && importCorePaperMenuItem.parentNode) importCorePaperMenuItem.parentNode.removeChild(importCorePaperMenuItem);
  if (connectMenuItem && connectMenuItem.parentNode) connectMenuItem.parentNode.removeChild(connectMenuItem);
  if (analyzeMenuItem && analyzeMenuItem.parentNode) analyzeMenuItem.parentNode.removeChild(analyzeMenuItem);
  if (markdownMenuItem && markdownMenuItem.parentNode) markdownMenuItem.parentNode.removeChild(markdownMenuItem);
  if (subscriptionMenuItem && subscriptionMenuItem.parentNode) subscriptionMenuItem.parentNode.removeChild(subscriptionMenuItem);
  if (subscriptionImportMenuItem && subscriptionImportMenuItem.parentNode) subscriptionImportMenuItem.parentNode.removeChild(subscriptionImportMenuItem);
  if (subscriptionInboxMenuItem && subscriptionInboxMenuItem.parentNode) subscriptionInboxMenuItem.parentNode.removeChild(subscriptionInboxMenuItem);
  if (communityMenuItem && communityMenuItem.parentNode) communityMenuItem.parentNode.removeChild(communityMenuItem);
  if (communityPublishMenuItem && communityPublishMenuItem.parentNode) communityPublishMenuItem.parentNode.removeChild(communityPublishMenuItem);
  if (controlCenterMenuItem && controlCenterMenuItem.parentNode) controlCenterMenuItem.parentNode.removeChild(controlCenterMenuItem);
  menuItem = null;
  collectionMenuItem = null;
  migrateMenuItem = null;
  migrationSnapshotMenuItem = null;
  annotationSyncMenuItem = null;
  importCorePaperMenuItem = null;
  connectMenuItem = null;
  analyzeMenuItem = null;
  markdownMenuItem = null;
  subscriptionMenuItem = null;
  subscriptionInboxMenuItem = null;
  subscriptionImportMenuItem = null;
  communityMenuItem = null;
  communityPublishMenuItem = null;
  controlCenterMenuItem = null;
}

function startup(data = {}) {
  if (typeof Zotero === "undefined") return;
  rememberPluginRoot(data);
  Zotero.PaperFlowPreferences = {
    get: prefGet,
    set: prefSet,
    connect: connectCore,
    readerDiscussionStatus,
    installedVault: () => Boolean(configuredCore()?.localSession),
    status: authenticatedCoreStatus,
    archiveHealth,
    auditArchive: uid => auditArchive(uid),
    async jobs() {
      const client = configuredCore();
      if (!client) throw new Error("尚未配对");
      return client.jobs(50);
    },
    async jobAction(jobId, action) {
      const client = configuredCore();
      if (!client) throw new Error("尚未配对");
      if (action === "retry") return client.retryJob(jobId);
      if (action === "cancel") return client.cancelJob(jobId);
      throw new Error("未知作业操作");
    },
    validateUrl(value) {
      const Client = loadCoreClient();
      if (!Client) throw new Error("Core client 模块加载失败");
      return new Client(value).baseUrl;
    },
    changed() {
      coreClient = configuredCore();
      restartReading();
      if (zoteroUi) {
        zoteroUi.analysisProfile = prefGet("extensions.paperflow-zotero.analysisProfile", "full_analysis");
        zoteroUi.debounceMs = Number(prefGet("extensions.paperflow-zotero.eventDebounceMs", 10000));
      }
    },
    importPaper: importPaperFromCore,
    openControlCenter,
  };
  if (Zotero.PreferencePanes?.register) {
    Promise.resolve(Zotero.PreferencePanes.register({
      pluginID: "paperflow-zotero@threeyang",
      id: "paperflow-zotero-preferences",
      label: "PaperFlow",
      image: "icons/paperflow.svg",
      src: "preferences.xhtml",
      scripts: ["src/preferences.js"],
    })).catch((error) => Zotero.logError?.(error));
  }
  for (const win of Zotero.getMainWindows?.() || [Zotero.getMainWindow?.()]) {
    addToolsMenu(win);
    connectMacReader(win);
  }
  addMenuItem();
  coreClient = configuredCore();
  if (coreClient?.localSession) startInstalledCore().catch(error => Zotero.debug?.(String(error)));
  startArchivePolling();
  startReaderDiscussions();
  restartReading();
  const Reader = loadZoteroReader();
  if (Reader) {
    readerIntegration = new Reader(Zotero, {
      clientProvider: () => { if (!coreClient) coreClient = configuredCore(); return coreClient; },
      notify,
    });
  }
  const Ui = loadZoteroUi();
  if (Ui) {
    zoteroUi = new Ui(Zotero, {
      pluginID: "paperflow-zotero@threeyang",
      rootURI: pluginRootURI,
      notify,
      openControlCenter: () => openControlCenter(),
      prepareReading: openGptProReading,
      statusProvider: (itemKey) => {
        if (!coreClient) coreClient = configuredCore();
        return coreClient ? coreClient.itemStatus(itemKey) : Promise.resolve({ linked: false, sync: "未连接 Core" });
      },
      annotationProvider: (paperUid) => {
        if (!coreClient) coreClient = configuredCore();
        return coreClient ? coreClient.annotations(paperUid) : Promise.resolve({ count: 0 });
      },
      debounceMs: Number(prefGet("extensions.paperflow-zotero.eventDebounceMs", "10000")),
      analysisProfile: prefGet("extensions.paperflow-zotero.analysisProfile", "full_analysis"),
      eventPublisher: syncPersonalLibraryPaper,
      isArchiveWrite,
    });
    zoteroUi.start();
  }
  const notifier = {
    notify(event, type, ids) {
      if (readingWorkflow && readingWorkflow.client !== coreClient) restartReading();
      try { readingWorkflow?.notify(event, type, ids); }
      catch (error) { Zotero.debug?.("PaperFlow 精读 · " + error.message); }
      // The event contains only public Zotero object fields and is sent to
      // the authenticated loopback Core. It never opens zotero.sqlite.
      if (event === "add" || event === "modify") {
        Zotero.debug(`PaperFlow observed ${type}:${ids.length}`);
        if (type === "item") scheduleAnnotationMirror(ids, event);
      } else if (event === "delete" && type === "item") {
        // The annotation object may already be unavailable. Core locates the
        // existing mirror by annotation key and marks it deleted.
        scheduleAnnotationMirror(ids, "delete");
      }
    },
  };
  if (Zotero.Notifier && Zotero.Notifier.registerObserver) {
    observers.push(Zotero.Notifier.registerObserver(notifier, ["item", "tab"]));
  }
}

function shutdown() {
  readingWorkflow?.close();
  readingWorkflow = null;
  if (macReaderRouter) macReaderRouter.closed = true;
  for (const detach of macReaderWindows.values()) detach();
  macReaderWindows.clear();
  macReaderRouter = null;
  stopReaderDiscussions?.();
  stopReaderDiscussions = null;
  readerWindow = null;
  archiveGeneration++;
  cancelArchiveTimer?.();
  cancelArchiveTimer = null;
  archiveWrites.clear();
  for (const timer of annotationTimers.values()) clearTimeout(timer);
  annotationTimers.clear();
  for (const timer of projectionTimers.values()) clearTimeout(timer);
  projectionTimers.clear();
  if (zoteroUi) zoteroUi.stop();
  zoteroUi = null;
  if (controlCenter) controlCenter.close();
  controlCenter = null;
  readerIntegration = null;
  pluginRootURI = "";
  if (typeof Zotero !== "undefined" && Zotero.Notifier) {
    for (const id of observers.splice(0)) Zotero.Notifier.unregisterObserver(id);
  }
  removeMenuItem();
  for (const node of toolsMenus.values()) node.remove();
  toolsMenus.clear();
  if (typeof Zotero !== "undefined") delete Zotero.PaperFlowPreferences;
}

function addToolsMenu(win) {
  const doc = win?.document;
  const popup = doc?.getElementById("menu_ToolsPopup");
  if (!popup || toolsMenus.has(win)) return;
  const create = (tag) => doc.createXULElement ? doc.createXULElement(tag) : doc.createElement(tag);
  const menu = create("menu");
  menu.id = "paperflow-zotero-tools";
  menu.setAttribute("label", "PaperFlow");
  const children = create("menupopup");
  for (const [label, action] of [
    ["设置…", () => Zotero.Utilities.Internal.openPreferences("paperflow-zotero-preferences")],
    ["连接 Core…", configureCore],
    ["查看状态", coreStatus],
    ...(Zotero.isMac ? [[prefGet(macReaderPref + "enabled", false) ? "关闭 ChatGPT 论文模式" : "启用 ChatGPT 论文模式", async event => {
      try {
        const enable = !prefGet(macReaderPref + "enabled", false);
        if (enable) await macReaderEdge("check");
        prefSet(macReaderPref + "enabled", enable);
        event.target.setAttribute("label", enable ? "关闭 ChatGPT 论文模式" : "启用 ChatGPT 论文模式");
      } catch (error) { notify(error.message); }
    }]] : []),
    ["从 Core 导入论文及 PDF…", importPaperFromCore],
    ["打开控制中心", openControlCenter],
  ]) {
    const item = create("menuitem");
    item.setAttribute("label", label);
    item.addEventListener("command", action);
    children.appendChild(item);
  }
  menu.appendChild(children);
  popup.appendChild(menu);
  toolsMenus.set(win, menu);
}

function onMainWindowLoad({ window }) {
  connectMacReader(window);
  if (coreClient) startReaderDiscussions(window);
  restartReading(window);
  addToolsMenu(window);
  addMenuItem();
}

function onMainWindowUnload({ window }) {
  if (readingWorkflow?.win === window) {
    readingWorkflow.close();
    readingWorkflow = null;
    const replacement = Zotero.getMainWindows?.().find(win => win !== window && !win.closed);
    if (replacement) restartReading(replacement);
  }
  macReaderWindows.get(window)?.();
  macReaderWindows.delete(window);
  if (readerWindow === window) {
    stopReaderDiscussions?.();
    stopReaderDiscussions = null;
    readerWindow = null;
    const replacement = Zotero.getMainWindows?.().find(win => win !== window && !win.closed);
    if (replacement) startReaderDiscussions(replacement);
  }
  toolsMenus.get(window)?.remove();
  toolsMenus.delete(window);
}

function install() {}
function uninstall() {}
