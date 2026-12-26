"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const Module = require("node:module");
const os = require("node:os");
const path = require("node:path");
const { runInNewContext } = require("node:vm");

const fixtureVaultRoot = fs.mkdtempSync(
  path.join(os.tmpdir(), "paperflow-automation-vault-")
);
fs.mkdirSync(path.join(fixtureVaultRoot, ".paperflow"), { recursive: true });
fs.writeFileSync(
  path.join(fixtureVaultRoot, ".paperflow", "workspace.yaml"),
  "workspace_name: Lifecycle Test\ntimezone: Asia/Shanghai\n",
  "utf8"
);

let layoutReady;
const vaultEvents = [];
const registeredEvents = [];
const registeredIntervals = [];
const registeredViews = [];
const ribbonIcons = [];
const registeredCommands = [];
const saved = [];
const openedLinks = [];
let revealedLeaf = null;
let openedModal = null;

class FakeElement {
  constructor(tag = "div", options = {}) {
    this.tag = tag;
    this.children = [];
    this.classes = new Set();
    this.listeners = {};
    this.text = options.text || "";
    if (options.cls) {
      for (const name of String(options.cls).split(/\s+/).filter(Boolean)) {
        this.classes.add(name);
      }
    }
  }

  createDiv(options = {}) {
    return this.createEl("div", options);
  }

  createEl(tag, options = {}) {
    const child = new FakeElement(tag, options);
    this.children.push(child);
    return child;
  }

  createSpan(options = {}) {
    return this.createEl("span", options);
  }

  addClass(name) {
    this.classes.add(name);
  }

  addEventListener(name, callback) {
    this.listeners[name] = callback;
  }

  empty() {
    this.children = [];
  }

  setText(value) {
    this.text = String(value);
  }

  toggleClass(name, enabled) {
    if (enabled) this.classes.add(name);
    else this.classes.delete(name);
  }

  findByClass(name) {
    const result = this.classes.has(name) ? [this] : [];
    return result.concat(...this.children.map((child) => child.findByClass(name)));
  }

  findByTag(tag) {
    const result = this.tag === tag ? [this] : [];
    return result.concat(...this.children.map((child) => child.findByTag(tag)));
  }
}

class Plugin {
  constructor() {
    this.app = {
      workspace: {
        onLayoutReady(callback) {
          layoutReady = callback;
        },
        getLeavesOfType() {
          return [];
        },
        getRightLeaf() {
          return {
            async setViewState(state) {
              this.state = state;
            }
          };
        },
        revealLeaf(leaf) {
          revealedLeaf = leaf;
        },
        async openLinkText(target, source, newLeaf) {
          openedLinks.push({ target, source, newLeaf });
        },
        on(name, callback) {
          return { name, callback };
        }
      },
      metadataCache: {
        getFileCache() {
          return { frontmatter: null };
        }
      },
      vault: {
        adapter: {
          getBasePath() {
            return fixtureVaultRoot;
          }
        },
        on(name, callback) {
          vaultEvents.push({ name, callback });
          return { name };
        },
        getMarkdownFiles() {
          return [];
        }
      },
      commands: {
        commands: {},
        executeCommandById() {
          return false;
        }
      }
    };
  }

  async loadData() {
    return {
      enabled: true,
      dailyLocalTime: "08:00",
      inboxIntervalMinutes: 5,
      runtime: { lastDailyDate: "2026-07-17" }
    };
  }

  async saveData(value) {
    saved.push(value);
  }

  addStatusBarItem() {
    return {
      setText() {},
      setAttr() {}
    };
  }

  addCommand(command) {
    registeredCommands.push(command);
  }
  addSettingTab() {}
  addRibbonIcon(icon, title) {
    ribbonIcons.push({ icon, title });
  }
  registerView(type, factory) {
    registeredViews.push({ type, factory });
  }
  register(disposer) {
    this.disposer = disposer;
  }
  registerEvent(event) {
    registeredEvents.push(event);
  }
  registerInterval(interval) {
    registeredIntervals.push(interval);
  }
}

class PluginSettingTab {}
class Setting {}
class Notice {
  constructor(message) { this.message = message; }
  hide() { this.hidden = true; }
}
class ItemView {
  constructor(leaf) {
    this.leaf = leaf;
    this.app = leaf.app;
    this.contentEl = new FakeElement();
    this.containerEl = this.contentEl;
  }
  registerInterval(interval) {
    registeredIntervals.push(interval);
  }
}
class Modal {
  constructor(app) {
    this.app = app;
    this.contentEl = new FakeElement();
  }
  open() {
    openedModal = this;
    this.onOpen?.();
  }
  close() {
    this.onClose?.();
  }
}

const originalLoad = Module._load;
const relativeModuleRequests = [];
Module._load = function load(request, parent, isMain) {
  if (request === "obsidian") {
    return {
      Plugin,
      PluginSettingTab,
      Setting,
      Notice,
      ItemView,
      Modal,
      setIcon() {},
      parseYaml(value) {
        return { obsidian: { scheduler_owner: /^  scheduler_owner: (core|obsidian)$/m.exec(value)?.[1] } };
      },
      Platform: { isDesktopApp: true }
    };
  }
  if (/^\.\.?[\\/]/.test(request)) {
    relativeModuleRequests.push(request);
    const error = new Error(`Cannot find module '${request}'`);
    error.code = "MODULE_NOT_FOUND";
    throw error;
  }
  return originalLoad.call(this, request, parent, isMain);
};

let nextTimer = 1;
global.window = {
  setInterval() {
    return nextTimer++;
  },
  setTimeout() {
    return nextTimer++;
  },
  clearTimeout() {}
};

async function submitFormIntoEmptyVault() {
  const script = path.join(__dirname, "../../integrations/obsidian-form-flow/scripts/paper-import-request.js");
  const exports = {};
  runInNewContext(fs.readFileSync(script, "utf8"), { exports, crypto: require("node:crypto") });
  class Folder {}
  const folders = new Map();
  const requests = new Map();
  const vault = {
    getAbstractFileByPath: (name) => folders.get(name),
    createFolder: async (name) => {
      await Promise.resolve();
      if (folders.has(name)) throw new Error("Folder already exists");
      const parent = path.posix.dirname(name);
      if (parent !== ".") assert.ok(folders.has(parent), `Missing parent ${parent}`);
      folders.set(name, new Folder());
    },
    create: async (name, content) => {
      assert.ok(folders.has(path.posix.dirname(name)));
      requests.set(name, content);
    }
  };
  const moment = () => ({ utcOffset: () => ({ format: () => "2026-11-29T12:00:00+08:00" }) });
  moment.locale = () => "en";
  const context = {
    app: { vault },
    form: { "论文链接或 ID": "https://arxiv.org/abs/2504.16054", "备注": "A private reading note." },
    obsidian: { TFolder: Folder, stringifyYaml: JSON.stringify },
    Notice: class {},
    moment
  };
  await Promise.all([exports.default.entry.call({ $context: context }), exports.default.entry.call({ $context: context })]);
  assert.deepEqual([...folders.keys()], ["50 Inbox", "50 Inbox/Paper Requests"]);
  assert.equal(requests.size, 2);
  for (const [name, content] of requests) {
    assert.match(name, /^50 Inbox\/Paper Requests\/.+\.md$/);
    assert.match(content, /A private reading note\./);
  }
}

async function main() {
  await submitFormIntoEmptyVault();
  const pluginMain = path.resolve(
    __dirname,
    "../../integrations/obsidian-paperflow-automation/main.js"
  );
  const originalCwd = process.cwd();
  let AutomationPlugin;
  try {
    process.chdir(os.tmpdir());
    AutomationPlugin = require(pluginMain);
  } finally {
    process.chdir(originalCwd);
  }
  assert.deepEqual(relativeModuleRequests, []);
  const { resolveWorkspacePython, controlCommands } = AutomationPlugin.__test;
  const relocated = fs.mkdtempSync(path.join(os.tmpdir(), "paperflow-relocated-"));
  const windows = ".paperflow/.venv/Scripts/python.exe";
  const mac = ".paperflow/.venv/bin/python";
  const custom = "environments/custom/python";
  try {
    for (const relative of [windows, mac, custom]) {
      const file = path.join(relocated, relative);
      fs.mkdirSync(path.dirname(file), { recursive: true });
      fs.writeFileSync(file, "");
    }
    assert.equal(resolveWorkspacePython(relocated, { pythonRelativePath: windows }, "darwin"), path.join(relocated, mac));
    assert.equal(resolveWorkspacePython(relocated, { pythonRelativePath: mac }, "win32"), path.join(relocated, windows));
    assert.equal(resolveWorkspacePython(relocated, { pythonRelativePath: custom }, "darwin"), path.join(relocated, custom));
    const moved = { preferVaultPython: false, pythonExecutable: "P:\\previous\\.venv\\Scripts\\python.exe" };
    assert.equal(resolveWorkspacePython(relocated, moved, "darwin"), path.join(relocated, mac));
    assert.equal(resolveWorkspacePython(relocated, { ...moved, pythonExecutable: process.execPath }, "darwin"), process.execPath);
    assert.equal(resolveWorkspacePython(relocated, { ...moved, pythonExecutable: "my-python" }, "darwin"), "my-python");
    assert.equal(resolveWorkspacePython(relocated, { pythonRelativePath: "../../path" }, "darwin"), path.join(relocated, mac));
  } finally {
    fs.rmSync(relocated, { recursive: true, force: true });
  }
  const uid = "arxiv:2504.16054";
  const repository = "C:/Shared/Read Paper";
  for (const provider of ["chatgpt-web", "gemini-web", "deepseek-web"]) {
    const payload = { paperUid: uid, provider, repository, vault: fixtureVaultRoot };
    assert.throws(() => controlCommands("web-prepare", payload));
    assert.deepEqual(controlCommands("web-prepare", { ...payload, allowPdfUpload: true }),
      [["paper", "analyze", uid, "--web-prepare", provider, "--allow-pdf-upload", "--gpt-pro"]]);
    assert.deepEqual(controlCommands("readpaper-auto-enable", payload),
      [["readpaper", "auto-sync", "enable", "--repository", repository, "--provider", provider, "--vault", fixtureVaultRoot, "--summary"]]);
    assert.deepEqual(controlCommands("readpaper-auto-pause", payload), [["readpaper", "auto-sync", "pause", "--vault", fixtureVaultRoot, "--summary"]]);
    assert.deepEqual(controlCommands("readpaper-auto-status", payload), [["readpaper", "auto-sync", "status", "--vault", fixtureVaultRoot, "--summary"]]);
    assert.deepEqual(controlCommands("readpaper-import", payload),
      [["readpaper", "import-analysis", uid, "--provider", provider, "--repository", repository, "--vault", fixtureVaultRoot]]);
  }
  assert.throws(() => controlCommands("web-prepare", { paperUid: uid, provider: "other", allowPdfUpload: true }));
  assert.deepEqual(controlCommands("import-web-result", { resultFile: "C:/Web Result/reply.json" }),
    [["paper", "import-web-result", "--", "C:/Web Result/reply.json"]]);
  assert.deepEqual(controlCommands("readpaper-health", { vault: fixtureVaultRoot }),
    [["readpaper", "health", "--vault", fixtureVaultRoot, "--summary"]]);
  assert.deepEqual(controlCommands("readpaper-recheck", { paperUid: uid, vault: fixtureVaultRoot }),
    [["readpaper", "recheck", uid, "--vault", fixtureVaultRoot]]);
  assert.deepEqual(controlCommands("readpaper-add", { paperUid: uid, repository, vault: fixtureVaultRoot }),
    [["readpaper", "add-paper", uid, "--repository", repository, "--vault", fixtureVaultRoot]]);
  const setupPlugin = new AutomationPlugin();
  setupPlugin.settings = AutomationPlugin.__test.mergedSettings({ enabled: true });
  setupPlugin.vaultRoot = () => fixtureVaultRoot;
  let setupSaved = 0;
  setupPlugin.saveSettings = async () => { setupSaved++; };
  setupPlugin.loadWorkspaceTimezone = async () => {};
  const setupRequests = [];
  setupPlugin.runControlAction = async (action, payload, options) => {
    setupRequests.push({ action, payload, options });
    return { code: 0, stdout: JSON.stringify(action === "onboard-plan"
      ? { status: "new", digest: "approved-digest", changes: ["welcome.md"], folders: [], conflicts: [] }
      : { status: "initialized", initialized: true, errors: [] }) };
  };
  const setup = new AutomationPlugin.__test.PaperFlowSetupModal(setupPlugin.app, setupPlugin);
  setup.probe = async () => ({ version: "1.5.1", onboarding: true });
  setup.open();
  await setup.preview();
  assert.equal(setup.stage, "preview");
  assert.equal(setupSaved, 0);
  await setup.initialize();
  assert.equal(setup.stage, "connections");
  assert.equal(setupPlugin.settings.enabled, false);
  assert.equal(setupRequests[1].payload.digest, "approved-digest");
  assert.equal(setupRequests[1].payload.vault, fixtureVaultRoot);
  assert.equal(setupSaved, 1);
  const reloadedPlugins = [];
  const originalSetupCommand = setup.command;
  const originalSetupPlugins = setup.app.plugins;
  let formFlow = {};
  setup.app.plugins = {
    getPlugin: (id) => id === "form-flow" ? formFlow : null,
    disablePlugin: async (id) => { reloadedPlugins.push(["disable", id]); formFlow = null; },
    enablePlugin: async (id) => { reloadedPlugins.push(["enable", id]); formFlow = {}; }
  };
  setup.command = async () => ({ status: "prepared", form: { reload_required: true } });
  await setup.prepareForm();
  assert.deepEqual(reloadedPlugins, [["disable", "form-flow"], ["enable", "form-flow"]]);
  assert.match(setup.message, /Form ready|录入表单已准备/);
  setup.command = async () => ({ status: "prepared", form: { reload_required: false } });
  await setup.prepareForm();
  assert.equal(reloadedPlugins.length, 2);
  setup.command = async () => ({ status: "needs-attention", conflicts: ["custom.cform"] });
  await setup.prepareForm();
  assert.equal(reloadedPlugins.length, 2);
  assert.match(setup.message, /custom\.cform/);
  setup.app.plugins = {};
  setup.command = async () => ({ status: "prepared", form: { reload_required: true } });
  await setup.prepareForm();
  assert.match(setup.message, /Reload Form Flow|重载 Form Flow/);
  setup.command = originalSetupCommand;
  setup.app.plugins = originalSetupPlugins;
  const closingSetup = new AutomationPlugin.__test.PaperFlowSetupModal(setupPlugin.app, setupPlugin);
  closingSetup.plan = { digest: "approved-digest" };
  const originalSetupAction = setupPlugin.runControlAction;
  const originalHasWorkspace = setupPlugin.hasWorkspace;
  setupPlugin.hasWorkspace = () => false;
  setupPlugin.settings.enabled = true;
  setupPlugin.runControlAction = async () => {
    assert.equal(setupPlugin.settings.enabled, false);
    closingSetup.close();
    return { code: 0, stdout: '{"initialized":true,"errors":[]}' };
  };
  await closingSetup.initialize();
  assert.equal(closingSetup.closed, true);
  assert.equal(setupPlugin.settings.enabled, false);
  setupPlugin.runControlAction = originalSetupAction;
  setupPlugin.hasWorkspace = originalHasWorkspace;
  const oldAction = setupPlugin.runControlAction;
  setupPlugin.runControlAction = async () => ({ code: 0, stdout: JSON.stringify({
    status: "verified", authenticated: true, base_url: "http://127.0.0.1:24567"
  }) });
  assert.equal((await setup.verifyCore()).base_url, "http://127.0.0.1:24567");
  assert.equal(setup.coreUrl, "http://127.0.0.1:24567");
  setupPlugin.runControlAction = async () => ({ code: 0, stdout: '{"status":"ready","authenticated":false}' });
  await assert.rejects(setup.verifyCore(), /unverified|未验证/);
  setupPlugin.runControlAction = oldAction;
  const failedSetup = new AutomationPlugin.__test.PaperFlowSetupModal(setupPlugin.app, setupPlugin);
  failedSetup.probe = async () => { throw new Error("Core missing"); };
  await failedSetup.perform(() => failedSetup.preview());
  assert.equal(failedSetup.stage, "environment");
  assert.equal(failedSetup.message, "Core missing");
  await assert.rejects(AutomationPlugin.__test.probeSetupRuntime(path.join(fixtureVaultRoot, "missing-python")));
  assert.throws(() => AutomationPlugin.__test.controlCommands("onboard-apply", { vault: fixtureVaultRoot }), /Preview digest/);
  const redact = AutomationPlugin.__test.redactAutomationLog;
  const redactionCases = [
    ["token=secret", "secret"],
    ["token: secret", "secret"],
    ['{"token": "json-secret-suffix"}', "json-secret-suffix"],
    ["{'password': 'single-quoted-secret'}", "single-quoted-secret"],
    ["Authorization: Bearer bearer-secret-suffix", "bearer-secret-suffix"],
    ["authorization=Bearer lower-secret-suffix", "lower-secret-suffix"],
    ["Cookie: session=cookie-secret-suffix", "cookie-secret-suffix"],
    ["Set-Cookie: session=set-cookie-secret-suffix", "set-cookie-secret-suffix"],
    ["OPENAI_API_KEY=env-openai-secret", "env-openai-secret"],
    ["ANTHROPIC_API_KEY=env-anthropic-secret", "env-anthropic-secret"],
    ["GITHUB_TOKEN=env-github-secret", "env-github-secret"],
    ['PaSsWoRd: "mixed-case-secret"', "mixed-case-secret"]
  ];
  for (const [input, secret] of redactionCases) {
    const output = redact(input);
    assert.ok(!output.includes(secret), `${input} leaked through as ${output}`);
    assert.match(output, /\[REDACTED\]/);
  }
  const streamingRedactor = AutomationPlugin.__test.createAutomationLogRedactor();
  assert.equal(streamingRedactor.push("Authorization: Bea"), "");
  const splitOutput = streamingRedactor.push("rer split-secret\n");
  assert.ok(!splitOutput.includes("split-secret"));
  assert.match(splitOutput, /\[REDACTED\]/);
  assert.equal(streamingRedactor.flush(), "");
  const chineseOutput = Buffer.from('{"status":"论文已同步"}\n');
  const decoder = AutomationPlugin.__test.createAutomationLogRedactor();
  const split = chineseOutput.indexOf("文") + 1;
  const received = decoder.push(chineseOutput.subarray(0, split)) +
    decoder.push(chineseOutput.subarray(split)) + decoder.flush();
  assert.equal(JSON.parse(received).status, "论文已同步");
  const summarized = AutomationPlugin.__test.redactCommandArguments([
    "annotation",
    "create",
    "--paper-uid",
    "arxiv:1",
    "--body",
    "private annotation body",
    "--selected-text=private selection",
    "--token",
    "private-token"
  ]);
  assert.deepEqual(summarized, [
    "annotation", "create", "--paper-uid", "arxiv:1",
    "--body", "[REDACTED]", "--selected-text=[REDACTED]",
    "--token", "[REDACTED]"
  ]);
  assert.equal(typeof AutomationPlugin.__test.openReadingWorkspace, "function");
  assert.equal(
    AutomationPlugin.__test.workspaceTimezoneFromYaml(
      "workspace_name: Test\ntimezone: \"Asia/Tokyo\"\nlanguage: auto\n"
    ),
    "Asia/Tokyo"
  );
  assert.throws(
    () => AutomationPlugin.__test.workspaceTimezoneFromYaml(
      "workspace_name: Test\ntimezone: Mars/Olympus\n"
    ),
    /Invalid Workspace timezone/
  );

  const paper = { path: "10 Papers/2025/pi05.md", extension: "md" };
  const pdf = { path: "80 Attachments/Papers/2025/2504.16054/v1.pdf", extension: "pdf" };
  const annotation = { path: "Private Notes/Annotations/arxiv_2504.16054/index.md" };
  const review = { path: "60 Reviews/2025/arxiv_2504.16054.review.md" };
  const community = { path: "70 Community/2025/arxiv_2504.16054.community.md" };
  const files = new Map([
    [pdf.path, pdf],
    [annotation.path, annotation],
    [review.path, review],
    [community.path, community]
  ]);
  const layoutLeaves = [];
  const makeLeaf = (name) => {
    const leaf = {
      name,
      async openFile(file) {
        this.file = file;
      }
    };
    layoutLeaves.push(leaf);
    return leaf;
  };
  const pdfLeaf = makeLeaf("pdf");
  const annotationLeaf = makeLeaf("annotation");
  const reviewLeaf = makeLeaf("review");
  const communityLeaf = makeLeaf("community");
  const layoutWorkspace = {
    getActiveFile() {
      return paper;
    },
    getLeaf(kind, direction) {
      assert.equal(kind, "split");
      assert.equal(direction, "vertical");
      return pdfLeaf;
    },
    createLeafBySplit(anchor, direction) {
      assert.equal(anchor, pdfLeaf);
      assert.equal(direction, "horizontal");
      return reviewLeaf;
    },
    getRightLeaf(split) {
      return split ? communityLeaf : annotationLeaf;
    },
    async revealLeaf(leaf) {
      await Promise.resolve();
      this.revealedLeaf = leaf;
    },
    setActiveLeaf(leaf, options) {
      this.activeLeaf = leaf;
      this.activeOptions = options;
    }
  };
  const layoutApp = {
    workspace: layoutWorkspace,
    metadataCache: {
      getFileCache() {
        return {
          frontmatter: {
            type: "paper",
            paper_uid: "arxiv:2504.16054",
            paper_year: 2025,
            paper_pdf_path: pdf.path
          }
        };
      }
    },
    vault: {
      getAbstractFileByPath(filePath) {
        return files.get(filePath);
      }
    }
  };
  const workspacePlugin = new AutomationPlugin();
  workspacePlugin.app = layoutApp;
  let indexRequest = null;
  workspacePlugin.runControlAction = async (action, payload) => {
    indexRequest = { action, payload };
    return { code: 0, stdout: JSON.stringify({ path: annotation.path }), stderr: "" };
  };
  const layoutResult = await workspacePlugin.openPaperReadingWorkspace();
  assert.deepEqual(indexRequest, {
    action: "annotation-index",
    payload: { paperUid: "arxiv:2504.16054" }
  });
  assert.equal(new Set(layoutLeaves).size, 4);
  assert.equal(pdfLeaf.file, pdf);
  assert.equal(annotationLeaf.file, annotation);
  assert.equal(reviewLeaf.file, review);
  assert.equal(communityLeaf.file, community);
  assert.equal(layoutWorkspace.revealedLeaf, pdfLeaf);
  assert.equal(layoutWorkspace.activeLeaf, pdfLeaf);
  const originalOpen = pdfLeaf.openFile;
  pdfLeaf.openFile = () => new Promise(() => {});
  const loadingResult = await AutomationPlugin.__test.openReadingWorkspace(layoutApp, {
    annotationPath: annotation.path, pdfLoadTimeoutMs: 5
  });
  assert.equal(loadingResult.pdfLoading, true);
  assert.equal(annotationLeaf.file, annotation);
  assert.equal(reviewLeaf.file, review);
  assert.equal(communityLeaf.file, community);
  pdfLeaf.openFile = originalOpen;
  for (const leaf of layoutLeaves) leaf.view = { file: leaf.file };
  layoutWorkspace.getLeavesOfType = () => layoutLeaves;
  const savedGetLeaf = layoutWorkspace.getLeaf;
  layoutWorkspace.getLeaf = () => { throw new Error("Duplicate reading pane"); };
  await workspacePlugin.openPaperReadingWorkspace();
  layoutWorkspace.getLeaf = savedGetLeaf;
  delete layoutWorkspace.getLeavesOfType;
  assert.deepEqual(layoutWorkspace.activeOptions, { focus: true });
  assert.deepEqual(layoutResult, {
    paper: paper.path,
    pdf: pdf.path,
    annotation: annotation.path,
    review: review.path,
    community: community.path
  });
  assert.deepEqual(AutomationPlugin.__test.activePaperContext({
    workspace: { getActiveFile: () => pdf },
    vault: { getMarkdownFiles: () => [paper] },
    metadataCache: {
      getFileCache: () => ({
        frontmatter: {
          type: "paper",
          paper_uid: "arxiv:2504.16054",
          paper_pdf_path: pdf.path,
          paper_arxiv_version: "v1"
        }
      })
    }
  }), {
    paperUid: "arxiv:2504.16054",
    pdfPath: pdf.path,
    pdfVersion: 1
  });
  assert.deepEqual(
    AutomationPlugin.__test.controlCommands("paper-add", {
      value: "2607.00001",
      priority: 5,
      ai: false
    }),
    [[
      "paper", "add", "2607.00001", "--priority", "5", "--no-ai"
    ]]
  );
  assert.deepEqual(
    AutomationPlugin.__test.controlCommands("paper-analyze", {
      paperUid: "arxiv:2607.15275",
      provider: "configured"
    }),
    [["paper", "analyze", "arxiv:2607.15275"]]
  );
  assert.deepEqual(
    AutomationPlugin.__test.controlCommands("paper-analyze", {
      paperUid: "arxiv:2607.15275",
      provider: "codex"
    }),
    [["paper", "analyze", "arxiv:2607.15275", "--provider", "codex"]]
  );
  assert.deepEqual(
    AutomationPlugin.__test.controlCommands("paper-analyze", {
      paperUid: "arxiv:2607.15275",
      provider: "openai-api"
    }),
    [["paper", "analyze", "arxiv:2607.15275", "--provider", "openai-api"]]
  );
  assert.deepEqual(
    AutomationPlugin.__test.controlCommands("paper-visuals"),
    [["paper", "visuals", "--all"]]
  );
  const selectionLink = "[[80 Attachments/Papers/2026/2607.00001/v3.pdf#page=9&selection=4,1,7,22&color=yellow]]";
  assert.deepEqual(
    AutomationPlugin.__test.parsePdfAnnotationLink(selectionLink),
    {
      raw: selectionLink,
      path: "80 Attachments/Papers/2026/2607.00001/v3.pdf",
      page: 9,
      selection: "4,1,7,22",
      color: "yellow"
    }
  );
  assert.deepEqual(
    AutomationPlugin.__test.parsePdfAnnotationLink(
      "[[80 Attachments/Papers/2026/2607.00001/v3.pdf#page=9&amp;selection=4,1,7,22&amp;color=yellow]]"
    ),
    {
      raw: selectionLink,
      path: "80 Attachments/Papers/2026/2607.00001/v3.pdf",
      page: 9,
      selection: "4,1,7,22",
      color: "yellow"
    }
  );
  const annotationPayloadValue = AutomationPlugin.__test.annotationPayload({
    paperUid: "arxiv:2607.00001",
    pdfPath: "80 Attachments/Papers/2026/2607.00001/v3.pdf",
    pdfVersion: 3
  }, {
    pdfLink: selectionLink,
    kind: "question",
    selectedText: "Why is this stable?",
    body: "Check the proof."
  });
  assert.deepEqual(
    AutomationPlugin.__test.controlCommands("annotation-create", annotationPayloadValue),
    [[
      "annotation", "create", "arxiv:2607.00001", selectionLink,
      "--kind", "question", "--motivation", "questioning",
      "--body", "Check the proof.",
      "--selected-text", "Why is this stable?",
      "--pdf-version", "3", "--apply"
    ]]
  );
  assert.deepEqual(
    AutomationPlugin.__test.controlCommands("annotation-index", {
      paperUid: "arxiv:2607.00001"
    }),
    [["annotation", "ensure-index", "arxiv:2607.00001", "--apply"]]
  );
  assert.throws(
    () => AutomationPlugin.__test.parsePdfAnnotationLink(
      "[[80 Attachments/paper.pdf#page=1&selection=fabricated%20text]]"
    ),
    /四个整数/
  );
  let executedCommand = "";
  const adapter = await AutomationPlugin.__test.copyPdfPlusSelectionLink({
    commands: {
      commands: { [AutomationPlugin.__test.PDF_PLUS_SELECTION_COMMAND]: {} },
      executeCommandById(command) {
        executedCommand = command;
        return true;
      }
    }
  }, "80 Attachments/Papers/2026/2607.00001/v3.pdf", {
    async readText() {
      return selectionLink;
    }
  });
  assert.equal(adapter.ok, true);
  assert.equal(adapter.link, selectionLink);
  assert.equal(executedCommand, "pdf-plus:copy-link-to-selection");
  assert.deepEqual(
    await AutomationPlugin.__test.copyPdfPlusSelectionLink(
      { commands: { commands: {}, executeCommandById() {} } },
      "80 Attachments/Papers/2026/2607.00001/v3.pdf",
      { async readText() { return selectionLink; } }
    ),
    { ok: false, reason: "command-unavailable" }
  );
  assert.deepEqual(
    AutomationPlugin.__test.controlCommands("rebuild-relationships"),
    [["rebuild-relationships"]]
  );
  assert.deepEqual(
    AutomationPlugin.__test.controlCommands("source-add", {
      url: "https://github.com/example/feed",
      name: "robotics-feed"
    }),
    [[
      "source",
      "add",
      "https://github.com/example/feed.git",
      "--name",
      "robotics-feed"
    ]]
  );
  assert.deepEqual(
    AutomationPlugin.__test.controlCommands("source-trust", {
      name: "robotics-feed",
      mode: "metadata-only"
    }),
    [["source", "trust", "robotics-feed", "metadata-only"]]
  );
  assert.deepEqual(
    AutomationPlugin.__test.controlCommands("publish-auto"),
    [["publish", "auto", "--push", "--confirm-automation"]]
  );
  assert.deepEqual(
    AutomationPlugin.__test.controlCommands("update-save", {
      repository: "https://github.com/example/PaperFlow",
      autoCheck: true,
      autoStage: true
    }),
    [[
      "update", "configure",
      "--repository-url", "https://github.com/example/PaperFlow.git",
      "--auto-check", "--auto-stage"
    ]]
  );
  assert.deepEqual(
    AutomationPlugin.__test.controlCommands("ai-save", {
      profile: "full_analysis",
      provider: "codex",
      model: "gpt-5.4",
      timeout: 1200,
      reasoningEffort: "high",
      fallback: true,
      reuseFeed: true,
      reanalyzeWhen: "identity-changed"
    }),
    [[
      "ai",
      "set-profile",
      "full_analysis",
      "--provider",
      "codex",
      "--model",
      "gpt-5.4",
      "--timeout",
      "1200",
      "--reasoning-effort",
      "high",
      "--fallback",
      "--reuse-feed",
      "--reanalyze-when",
      "identity-changed"
    ]]
  );
  assert.deepEqual(
    AutomationPlugin.__test.controlCommands("ai-save", {
      profile: "api_analysis",
      provider: "openai-api",
      model: "configured-api-model",
      timeout: 300
    }),
    [[
      "ai", "set-profile", "api_analysis", "--provider", "openai-api",
      "--model", "configured-api-model", "--timeout", "300", "--reasoning-effort", "",
      "--no-fallback", "--reuse-feed", "--reanalyze-when", "identity-changed"
    ]]
  );
  assert.deepEqual(
    AutomationPlugin.__test.controlCommands("ai-test", { profile: "api_analysis" }),
    [["ai", "test", "--profile", "api_analysis"]]
  );
  assert.deepEqual(
    AutomationPlugin.__test.controlCommands("publish-configure", {
      feedId: "robotics-feed",
      name: "Robotics Feed",
      publisherName: "Example",
      publisherUrl: "https://example.org",
      dataLicense: "USER-SELECTED",
      remote: "https://github.com/example/robotics-feed",
      branch: "main"
    })[0].slice(0, 6),
    [
      "publish",
      "configure",
      "--feed-id",
      "robotics-feed",
      "--name",
      "Robotics Feed"
    ]
  );
  assert.throws(
    () => AutomationPlugin.__test.controlCommands("shell", { command: "whoami" }),
    /不允许/
  );
  assert.throws(
    () => AutomationPlugin.__test.githubUrl("https://example.com/feed"),
    /github/
  );
  global.localStorage = { getItem: () => "zh-CN" };
  assert.equal(AutomationPlugin.__test.isChinese(), true);
  assert.equal(AutomationPlugin.__test.text("中文", "English"), "中文");
  assert.equal(
    Object.keys(AutomationPlugin.__test.PAPER_PROPERTY_LABELS_ZH).length,
    85
  );
  const propertyCss = AutomationPlugin.__test.propertyLabelCss();
  assert.match(propertyCss, /data-property-key="paper_title"/);
  assert.match(propertyCss, /content:"论文标题"/);
  assert.match(propertyCss, /metadata-property-key-input:focus/);
  global.localStorage = { getItem: () => "en" };
  assert.equal(AutomationPlugin.__test.isChinese(), false);
  assert.equal(AutomationPlugin.__test.text("中文", "English"), "English");
  const plugin = new AutomationPlugin();
  plugin.writeLocaleMarker = async () => {};
  plugin.checkDaily = async () => {};
  plugin.runJob = async () => {};

  await plugin.onload();
  assert.equal(plugin.activeChild, null);
  assert.equal(plugin.activeJob, null);
  assert.equal(plugin.activeJobStartedAt, "");
  assert.equal(plugin.activeJobAbortReason, "");
  assert.equal(typeof plugin.cancelActiveJob, "function");
  assert.deepEqual(
    AutomationPlugin.__test.windowsProcessTreeCommand(4321),
    {
      command: "taskkill",
      args: ["/PID", "4321", "/T", "/F"]
    }
  );
  const currentPaper = { path: "10 Papers/2607.00001.md", extension: "md" };
  plugin.app.workspace.getActiveFile = () => currentPaper;
  plugin.app.metadataCache.getFileCache = () => ({
    frontmatter: {
      type: "paper",
      paper_uid: "arxiv:2607.00001",
      paper_pdf_path: "80 Attachments/Papers/2026/2607.00001/v3.pdf",
      paper_arxiv_version: 3
    }
  });
  const annotationCommand = registeredCommands.find((item) => item.id === "create-pdf-annotation");
  assert.ok(annotationCommand);
  annotationCommand.callback();
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.ok(openedModal);
  assert.equal(openedModal.contentEl.findByClass("paperflow-annotation-modal").length, 1);
  assert.equal(openedModal.contentEl.findByClass("paperflow-annotation-field").length, 5);
  assert.equal(typeof layoutReady, "function");
  layoutReady();
  await new Promise((resolve) => setTimeout(resolve, 75));

  assert.deepEqual(
    vaultEvents.map((event) => event.name),
    ["create", "modify", "rename"]
  );
  assert.equal(registeredEvents.length, 4);
  assert.equal(registeredIntervals.length, 2);
  assert.equal(registeredViews.length, 1);
  assert.equal(registeredViews[0].type, "paperflow-control-center");
  assert.equal(ribbonIcons.length, 2);
  const view = registeredViews[0].factory({ app: plugin.app });
  await view.onOpen();
  assert.equal(view.contentEl.findByClass("paperflow-control-hero").length, 1);
  assert.equal(view.contentEl.findByClass("paperflow-automation-grid").length, 1);
  const selectOptions = view.contentEl.findByTag("select").map(
    (select) => select.children.map((option) => option.value)
  );
  assert.equal(selectOptions.filter((options) => options.includes("openai-api")).length, 2);
  assert.equal(selectOptions.filter((options) => options.includes("api_analysis")).length, 1);
  assert.equal(view.contentEl.findByClass("paperflow-automation-track").length, 3);
  assert.equal(view.contentEl.findByClass("paperflow-task-shelf").length, 1);
  assert.equal(view.contentEl.findByClass("paperflow-task-entry").length, 7);
  await view.contentEl
    .findByClass("paperflow-task-entry")[0]
    .findByClass("paperflow-action")[0]
    .listeners.click();
  assert.deepEqual(openedLinks, [
    {
      target: "90 System/Forms/Add Paper",
      source: "",
      newLeaf: true
    }
  ]);
  assert.equal(view.contentEl.findByClass("paperflow-primary-grid").length, 1);
  assert.equal(view.contentEl.findByClass("paperflow-agent-boundary").length, 1);
  assert.equal(view.contentEl.findByClass("paperflow-advanced-tools").length, 1);
  assert.equal(view.contentEl.findByClass("paperflow-advanced-tools")[0].findByClass("paperflow-automation-track").length, 3);
  assert.ok(view.contentEl.findByClass("paperflow-action").length >= 25);
  assert.equal(view.contentEl.findByClass("paperflow-output").length, 1);
  assert.equal(saved.length, 0);
  assert.ok(selectOptions.some(options => ["chatgpt-web", "deepseek-web", "gemini-web"].every(value => options.includes(value))));
  const originalAction = plugin.runControlAction;
  const webCommands = [];
  plugin.runControlAction = async (action, payload) => {
    webCommands.push(...controlCommands(action, payload));
    return { code: 0, stdout: JSON.stringify({ index_path: "00 Dashboard/ReadPaper.md" }) };
  };
  let clipboard = "";
  Object.defineProperty(globalThis, "navigator", { configurable: true, value: { clipboard: {
    readText: async () => clipboard, writeText: async value => { clipboard = value; }
  } } });
  const promptFile = path.join(fixtureVaultRoot, "test-prompt.txt");
  fs.writeFileSync(promptFile, "protocol and PDF identity");
  const prepareButton = view.contentEl.findByTag("button").find(button => /复制当前论文|Copy GPT Pro prompt/.test(button.text));
  const initialFile = plugin.app.workspace.getActiveFile;
  const initialCache = plugin.app.metadataCache;
  const viewAnalysis = view.contentEl.findByTag("button").find(button => /查看精读|View analysis/.test(button.text));
  const analysisCommand = registeredCommands.find(command => command.id === "open-current-reading");
  const analysisFile = { path: "Custom/reading.md", extension: "md" };
  const hubFile = { path: "Custom/paper.md", extension: "md" };
  const existingFiles = [hubFile];
  const filesOpened = [];
  const initialVault = plugin.app.vault;
  const initialLeaf = plugin.app.workspace.getLeaf;
  const analysisData = { type: "paper-ai-analysis", paper_uid: uid, paper_hub: hubFile.path };
  plugin.app.workspace.getActiveFile = () => hubFile;
  plugin.app.workspace.getLeaf = () => ({ openFile: async file => filesOpened.push(file) });
  plugin.app.vault = {
    getMarkdownFiles: () => existingFiles,
    getAbstractFileByPath: relative => existingFiles.find(file => file.path === relative),
  };
  plugin.app.metadataCache = { getFileCache: file => ({ frontmatter: file === hubFile
    ? { type: "paper", paper_uid: uid, paper_pdf_path: "Custom/current.pdf" } : analysisData }) };
  await viewAnalysis.listeners.click();
  assert.deepEqual(filesOpened, [], "opening a missing analysis never creates a blank file");
  existingFiles.push(analysisFile);
  await analysisCommand.callback();
  assert.deepEqual(filesOpened, [analysisFile]);
  analysisData.paper_uid = "arxiv:other";
  await viewAnalysis.listeners.click();
  analysisData.paper_uid = uid;
  existingFiles.push({ path: "Custom/ambiguous.md", extension: "md" });
  await viewAnalysis.listeners.click();
  assert.deepEqual(filesOpened, [analysisFile], "do not guess between mismatched or ambiguous analyses");
  plugin.app.workspace.getLeaf = initialLeaf;
  plugin.app.vault = initialVault;
  plugin.app.workspace.getActiveFile = () => ({ extension: "md" });
  plugin.app.metadataCache = { getFileCache: () => ({ frontmatter: {
    type: "paper", paper_uid: uid, paper_pdf_path: "example.pdf"
  } }) };
  plugin.settings.controlCenter.webProvider = "gemini-web";
  const catalogAction = plugin.runControlAction;
  let importedPath;
  const expectedArgs = ["--check-handoff"];
  plugin.runControlAction = async (action, payload) => {
    webCommands.push(...controlCommands(action, payload));
    if (action === "import-web-result") {
      importedPath = payload.resultFile;
      assert.equal(fs.readFileSync(importedPath, "utf8"), clipboard);
    }
    return { code: 0, stdout: JSON.stringify({ prompt_path: promptFile }) };
  };
  await prepareButton.listeners.click();
  assert.equal(clipboard, "protocol and PDF identity");
  assert.deepEqual(webCommands.pop(), ["paper", "analyze", uid, "--web-prepare", "gemini-web", "--allow-pdf-upload", "--gpt-pro"]);
  const paste = view.contentEl.findByTag("button").find(button => /导入已复制|Import copied/.test(button.text));
  for (const value of [
    '{"analysis":"fixture"}',
    '```json\n{"analysis":"fixture"}\n```',
    'JSON\n\n```\n{"analysis":"fixture"}\n```'
  ]) {
    clipboard = value;
    await paste.listeners.click();
    assert.deepEqual(webCommands.pop(), ["paper", "import-web-result", ...expectedArgs, "--", importedPath]);
    assert.equal(fs.existsSync(importedPath), false);
  }
  const expectedReply = { protocol: "paperflow.discussion.v1", question: "Why?" };
  clipboard = 'Explanation first.\n\n```json\n' + JSON.stringify(expectedReply) + '\n```';
  await paste.listeners.click();
  assert.deepEqual(webCommands.pop(), ["paper", "import-web-result", ...expectedArgs, "--", importedPath]);
  const writeback = view.contentEl.findByTag("button").find(button => /将已复制的追问|Save copied follow-up/.test(button.text));
  plugin.settings.controlCenter.readpaperRepository = "/local/ReadPaper";
  await writeback.listeners.click();
  assert.deepEqual(webCommands.pop(), ["paper", "import-web-result", ...expectedArgs, "--write-to-readpaper", "/local/ReadPaper", "--", importedPath]);
  for (const invalid of ["some other clipboard text", "{".repeat(4 * 1024 * 1024 + 1)]) {
    clipboard = invalid;
    await paste.listeners.click();
    assert.deepEqual(webCommands, []);
  }
  assert.deepEqual(controlCommands("readpaper-retry", { repository: "/local/ReadPaper", vault: fixtureVaultRoot }),
    [["readpaper", "retry-writebacks", "--repository", "/local/ReadPaper", "--vault", fixtureVaultRoot, "--summary"]]);
  const ai = { extension: "md" }, hub = { extension: "md" };
  const data = { type: "paper-ai-analysis", paper_hub: "hub.md", paper_uid: uid };
  const contextApp = {
    workspace: { getActiveFile: () => ai },
    vault: { getAbstractFileByPath: name => name === "hub.md" ? hub : null },
    metadataCache: { getFileCache: file => ({ frontmatter: file === ai ? data : {
      type: "paper", paper_uid: uid, paper_pdf_path: "v2.pdf", paper_arxiv_version: "v2"
    } }) }
  };
  assert.equal(AutomationPlugin.__test.activePaperContext(contextApp).pdfVersion, 2);
  data.paper_uid = "doi:other";
  assert.throws(() => AutomationPlugin.__test.activePaperContext(contextApp));
  globalThis.document = {
    createDocumentFragment: () => Object.assign(new FakeElement(), {
      append(...nodes) { this.children.push(...nodes); }
    }),
    createElement: tag => new FakeElement(tag)
  };
  const previousModal = openedModal;
  clipboard = JSON.stringify({ protocol: "paperflow.discussion.v1", provider: "deepseek-web" });
  const originalClipboard = clipboard;
  let acceptedBody;
  plugin.runControlAction = async (action, payload) => {
    if (payload.checkHandoff) return {code: 2, stdout: JSON.stringify({status: "handoff-mismatch",
      paper_uid: uid, provider: "deepseek-web", expected_paper: uid, expected_provider: "gemini-web"})};
    acceptedBody = fs.readFileSync(payload.resultFile, "utf8");
    return {code: 0, stdout: "{}"};
  };
  await paste.listeners.click();
  const reviewNotice = plugin.handoffNotice;
  assert.equal(openedModal, previousModal);
  clipboard = "unrelated new content";
  await reviewNotice.message.findByTag("button")[0].listeners.click();
  assert.equal(acceptedBody, originalClipboard);
  assert.equal(reviewNotice.hidden, true);
  assert.equal(plugin.handoffNotice, null);
  let picker;
  globalThis.document = { createElement: tag => {
    picker = new FakeElement(tag);
    picker.click = () => { picker.opened = true; };
    return picker;
  } };
  const fileButton = view.contentEl.findByTag("button").find(button => /导入 JSON 文件|Import JSON file/.test(button.text));
  plugin.runControlAction = catalogAction;
  fileButton.listeners.click();
  assert.ok(picker.opened && picker.type === "file");
  await picker.listeners.change();
  assert.deepEqual(webCommands, []);
  picker.files = [{ path: "C:/Web Result/reply.json" }];
  await picker.listeners.change();
  assert.deepEqual(webCommands.pop(), ["paper", "import-web-result", "--", picker.files[0].path]);
  delete globalThis.document;
  plugin.app.workspace.getActiveFile = initialFile;
  plugin.app.metadataCache = initialCache;
  plugin.settings.controlCenter.readpaperRepository = repository;
  const catalogButton = view.contentEl.findByTag("button").find(button => /同步并打开论文目录|Sync and open paper catalog/.test(button.text));
  await catalogButton.listeners.click();
  assert.deepEqual(webCommands.pop(), ["readpaper", "sync", "--repository", repository, "--vault", fixtureVaultRoot]);
  assert.equal(openedLinks.at(-1).target, "00 Dashboard/ReadPaper.md");
  plugin.runControlAction = originalAction;
  assert.equal(revealedLeaf.state.type, "paperflow-control-center");
  assert.equal(revealedLeaf.state.active, true);
  assert.equal(plugin.started, true);
  assert.equal(AutomationPlugin.__test.intervalDue("", 60), true);

  // Live Core ownership suppresses duplicate automatic jobs and delegates the subscription controls.
  plugin.runJob = AutomationPlugin.prototype.runJob.bind(plugin);
  const sessionDir = path.join(fixtureVaultRoot, ".paperflow", "state");
  fs.mkdirSync(sessionDir, { recursive: true });
  const sessionFile = path.join(sessionDir, "zotero-core-session.json");
  const runtimeDir = path.join(fixtureVaultRoot, ".paperflow", "runtime");
  fs.mkdirSync(runtimeDir, { recursive: true });
  const tokenFile = path.join(runtimeDir, "zotero-core-session.token");
  fs.writeFileSync(tokenFile, "test-core-token\n");
  let probes = 0;
  const updates = [];
  let liveOwner = "core";
  let nextScheduleRead;
  let redirectIdentity = false;
  let redirectSchedule = false;
  let redirectFollowed = false;
  const schedule = {
    ok: true, owner: "core", enabled: true, active: true, interval_minutes: 60,
    has_sources: true, running: false,
    last_sync_at: "2026-11-23T14:00:00Z", next_sync_at: "2026-11-23T15:00:00Z"
  };
  const healthServer = require("http").createServer(async (request, response) => {
    if (request.url === "/health") {
      probes += 1;
      assert.equal(request.headers.authorization, undefined);
      response.end(JSON.stringify({ ok: true, service: "paperflow-core", status: "ready", scheduler: { owner: liveOwner } }));
      return;
    }
    if (request.url === "/jobs?limit=1") {
      if (request.headers.authorization !== "Bearer test-core-token") {
        response.writeHead(401).end();
      } else if (redirectIdentity) {
        response.writeHead(302, { Location: "/redirect-target" }).end();
      } else {
        response.end(JSON.stringify({ ok: true, jobs: [] }));
      }
      return;
    }
    assert.equal(request.headers.authorization, "Bearer test-core-token");
    if (request.url === "/redirect-target") {
      redirectFollowed = true;
      response.end(JSON.stringify(schedule));
      return;
    }
    if (request.method === "GET" && redirectSchedule) {
      response.writeHead(302, { Location: "/redirect-target" }).end();
      return;
    }
    if (request.method === "GET" && nextScheduleRead) {
      const hold = nextScheduleRead;
      nextScheduleRead = null;
      await hold();
    }
    if (request.method === "POST") {
      let body = "";
      for await (const chunk of request) body += chunk;
      updates.push([request.url, JSON.parse(body)]);
      if (request.url.endsWith("/sync")) {
        schedule.running = true;
      } else {
        Object.assign(schedule, JSON.parse(body));
        schedule.active = schedule.enabled;
      }
    }
    response.end(JSON.stringify(schedule));
  });
  const localWorkspace = path.join(fixtureVaultRoot, ".paperflow", "workspace.local.yaml");
  const schedulePath = "/subscriptions/schedule";
  try {
    await new Promise(resolve => healthServer.listen(0, "127.0.0.1", resolve));
    const address = `http://127.0.0.1:${healthServer.address().port}`;
    fs.writeFileSync(sessionFile, JSON.stringify({ base_url: address }));
    // A stale session can point at a healthy Core belonging to a different vault.
    fs.writeFileSync(tokenFile, "previous-vault-session\n");
    const previousCheckDaily = plugin.checkDaily;
    let dailyChecks = 0;
    plugin.checkDaily = async () => { dailyChecks++; return true; };
    await plugin.checkAutomationTracks();
    assert.equal(dailyChecks, 1);
    fs.writeFileSync(tokenFile, "test-core-token\n");
    redirectIdentity = true;
    assert.equal(await plugin.coreOwnsAutomation(), false);
    assert.equal(redirectFollowed, false);
    redirectIdentity = false;
    await plugin.checkAutomationTracks();
    assert.equal(dailyChecks, 1);
    plugin.checkDaily = previousCheckDaily;
    assert.equal(await plugin.coreOwnsAutomation(), true);
    await plugin.runJob("daily", "schedule");
    assert.equal(plugin.runningJob, null);

    const controls = new FakeElement();
    await view.renderSubscriptionControls(controls);
    const toggle = controls.findByClass("paperflow-automation-toggle")[0].children[0];
    const interval = controls.findByClass("paperflow-automation-number")[0].children[1];
    const sync = controls.findByClass("paperflow-action")[0];
    const status = controls.findByClass("paperflow-track-status")[0];
    const initialSaveCount = saved.length;
    assert.equal(toggle.checked, true);
    assert.equal(interval.value, "60");
    assert.match(status.text, /2026-11-23 22:00:00/);
    assert.match(status.text, /2026-11-23 23:00:00/);
    let releaseRead;
    const readArrived = new Promise((resolve) => {
      nextScheduleRead = () => new Promise((release) => {
        releaseRead = release;
        resolve();
      });
    });
    const polling = view.refreshSourceSchedule();
    await readArrived;
    toggle.checked = false;
    const paused = toggle.listeners.change();
    try {
      assert.equal(toggle.disabled, true);
      assert.deepEqual(updates, []);
    } finally {
      releaseRead();
    }
    await polling;
    assert.equal(toggle.checked, false);
    assert.equal(toggle.disabled, true);
    await paused;
    assert.equal(toggle.checked, false);
    assert.equal(toggle.disabled, false);
    interval.value = "90";
    await interval.listeners.change();
    await sync.listeners.click();
    assert.equal(sync.disabled, true);
    assert.equal(saved.length, initialSaveCount);
    assert.equal(plugin.settings.sourceSyncEnabled, true);
    assert.equal(plugin.settings.sourceSyncIntervalMinutes, 60);
    assert.deepEqual(updates, [
      [schedulePath, { enabled: false }],
      [schedulePath, { interval_minutes: 90 }],
      [`${schedulePath}/sync`, {}],
    ]);

    redirectSchedule = true;
    await view.refreshSourceSchedule();
    assert.equal(redirectFollowed, false);
    assert.equal(toggle.disabled, true);
    assert.match(status.text, /unavailable|不可用/);

    redirectSchedule = false;
    liveOwner = "obsidian";
    await view.refreshSourceSchedule();
    const localToggle = controls.findByClass("paperflow-automation-toggle")[0].children[0];
    assert.notEqual(localToggle, toggle);
    assert.equal(localToggle.checked, true);
    assert.equal(Boolean(localToggle.disabled), false);
    assert.equal(controls.findByClass("paperflow-automation-number")[0].children[1].min, "5");

    liveOwner = "core";
    await view.refreshSourceSchedule();
    const coreToggle = controls.findByClass("paperflow-automation-toggle")[0].children[0];
    assert.notEqual(coreToggle, localToggle);
    assert.equal(coreToggle.checked, false);
    assert.equal(coreToggle.disabled, false);
    assert.equal(controls.findByClass("paperflow-automation-number")[0].children[1].value, "90");

    const probeCount = probes;
    fs.writeFileSync(sessionFile, JSON.stringify({ base_url: "http://example.com" }));
    assert.equal(await plugin.coreOwnsAutomation(), false);
    assert.equal(probes, probeCount);
    await assert.rejects(plugin.coreRequest(schedulePath), /loopback address/);
    fs.writeFileSync(sessionFile, JSON.stringify({ base_url: address.replace("127.0.0.1", "localhost") }));
    await assert.rejects(plugin.coreRequest(schedulePath), /loopback address/);
  } finally {
    await new Promise(resolve => healthServer.close(resolve));
  }
  fs.writeFileSync(localWorkspace, "obsidian:\n  scheduler_owner: core\n");
  assert.equal(await plugin.subscriptionConfiguredForCore(), true);
  const offlineControls = new FakeElement();
  await view.renderSubscriptionControls(offlineControls);
  assert.equal(offlineControls.findByClass("paperflow-automation-toggle")[0].children[0].disabled, true);
  assert.match(offlineControls.findByClass("paperflow-track-status")[0].text, /unavailable|不可用/);
  const spawnPaperFlow = plugin.spawnPaperFlow;
  let fallbackJobs = 0;
  plugin.spawnPaperFlow = async () => {
    fallbackJobs += 1;
    return { code: 0, stdout: "", stderr: "" };
  };
  await plugin.runJob("source-sync", "schedule");
  assert.equal(fallbackJobs, 1);
  plugin.spawnPaperFlow = async () => ({
    code: 0, stdout: JSON.stringify({
      enabled: true, checked_at: "2026-07-18T00:00:00Z", paper_count: 250, error_count: 0
    })
  });
  await plugin.runControlAction("readpaper-auto-status", { vault: fixtureVaultRoot });
  assert.match(plugin.settings.runtime.lastMessage, /250/);
  const attempts = [];
  plugin.spawnPaperFlow = async (_python, _source, _root, args) => {
    attempts.push(args);
    if (args.includes("--summary")) return {code: 2, stderr: "No such option: --summary"};
    return {code: 0, stdout: JSON.stringify({enabled: true, papers: {a: {}, b: {}}})};
  };
  const legacy = await plugin.runControlAction("readpaper-auto-status", {vault: fixtureVaultRoot});
  assert.equal(legacy.code, 0);
  assert.equal(attempts.length, 2);
  assert.deepEqual(attempts[1], attempts[0].slice(0, -1));
  plugin.spawnPaperFlow = async (_python, _source, _root, args) => {
    attempts.push(args);
    return {code: 2, stderr: "Invalid value for --vault"};
  };
  await plugin.runControlAction("readpaper-auto-pause", {vault: fixtureVaultRoot});
  assert.equal(attempts.length, 3, "never retry a failed operation for other errors");
  plugin.spawnPaperFlow = async () => {
    fallbackJobs++;
    return { code: 0, stdout: "", stderr: "" };
  };
  const savedSchedule = path.join(sessionDir, "subscription-schedule.json");
  fs.writeFileSync(savedSchedule, JSON.stringify({ enabled: false, interval_minutes: 90 }));
  assert.deepEqual(await plugin.sourceSyncFallback(), { enabled: false, minutes: 90 });
  await plugin.runJob("source-sync", "schedule");
  assert.equal(fallbackJobs, 1);
  fs.writeFileSync(localWorkspace, "obsidian:\n  scheduler_owner: obsidian\n");
  assert.deepEqual(await plugin.sourceSyncFallback(), { enabled: true, minutes: 60 });
  const ownerVariable = "PAPERFLOW__OBSIDIAN__SCHEDULER_OWNER";
  const previousOwner = process.env[ownerVariable];
  try {
    process.env[ownerVariable] = '"core"';
    assert.equal(await plugin.subscriptionConfiguredForCore(), true);
    assert.deepEqual(await plugin.sourceSyncFallback(), { enabled: false, minutes: 90 });
    fs.writeFileSync(localWorkspace, "obsidian:\n  scheduler_owner: core\n");
    process.env[ownerVariable] = "obsidian";
    assert.equal(await plugin.subscriptionConfiguredForCore(), false);
    assert.deepEqual(await plugin.sourceSyncFallback(), { enabled: true, minutes: 60 });
  } finally {
    if (previousOwner === undefined) delete process.env[ownerVariable];
    else process.env[ownerVariable] = previousOwner;
  }
  plugin.spawnPaperFlow = spawnPaperFlow;
  fs.unlinkSync(savedSchedule);
  fs.unlinkSync(localWorkspace);
  fs.unlinkSync(sessionFile);

  // Saving a control must not undo a newer Core run or restore a stale UI snapshot.
  const stateFile = plugin.runtimeStatePath();
  const coreTime = "2026-07-18T07:45:00+08:00";
  Object.assign(plugin.settings.runtime, {
    lastDailyAt: "2026-07-17T23:40:00Z", lastDailyDate: "2026-07-18",
    lastInboxAt: "2026-07-18T00:00:00Z", lastInboxExitCode: 0,
    lastMessage: "new UI status"
  });
  fs.writeFileSync(stateFile, JSON.stringify({
    lastDailyAt: coreTime, lastDailyDate: "2026-07-18", lastDailyExitCode: 1,
    lastInboxAt: coreTime, lastInboxExitCode: 1, lastMessage: "old status"
  }));
  await plugin.saveSettings();
  const merged = JSON.parse(fs.readFileSync(stateFile));
  assert.equal(merged.lastDailyAt, coreTime);
  assert.equal(merged.lastDailyExitCode, 1);
  assert.equal(merged.lastInboxExitCode, 0);
  assert.equal(merged.lastMessage, "new UI status");
  plugin.settings.runtime.lastMessage = "job started";
  await plugin.coreOwnsAutomation();
  assert.equal(plugin.settings.runtime.lastMessage, "job started");

  // Block the first disk write while the user changes a setting again.
  const originalSave = plugin.saveData;
  const writes = [];
  let releaseFirst, writing;
  const startedSave = new Promise(resolve => { writing = resolve; });
  const blocked = new Promise(resolve => { releaseFirst = resolve; });
  plugin.saveData = async value => {
    if (value.dailyLocalTime === "08:11") {
      writing();
      await blocked;
    }
    writes.push(value.dailyLocalTime);
  };
  plugin.settings.dailyLocalTime = "08:11";
  const firstSave = plugin.saveSettings();
  await startedSave;
  plugin.settings.dailyLocalTime = "08:12";
  const secondSave = plugin.saveSettings();
  releaseFirst();
  await Promise.all([firstSave, secondSave]);
  assert.deepEqual(writes, ["08:11", "08:12"]);
  plugin.saveData = async () => { throw new Error("save unavailable"); };
  plugin.settings.dailyLocalTime = "08:13";
  await assert.rejects(plugin.saveSettings(), /save unavailable/);
  plugin.spawnPaperFlow = async () => { fallbackJobs++; };
  await plugin.runJob("inbox", "manual");
  assert.equal(fallbackJobs, 1);
  plugin.spawnPaperFlow = spawnPaperFlow;
  assert.equal(plugin.runningJob, null);
  plugin.saveData = originalSave;
  await plugin.saveSettings();
  assert.equal(saved.at(-1).dailyLocalTime, "08:13");

  const childRoot = fs.mkdtempSync(
    path.join(os.tmpdir(), "paperflow-automation-child-")
  );
  plugin.runningJob = "timeout-test";
  const timeoutStarted = Date.now();
  const timedOut = await plugin.spawnPaperFlow(
    process.execPath,
    "",
    childRoot,
    ["-e", "setTimeout(() => {}, 60000)"],
    { action: "timeout-test", timeoutSeconds: 0.1, gracefulMs: 50 }
  );
  assert.equal(timedOut.code, 124);
  assert.equal(timedOut.timedOut, true);
  assert.ok(Date.now() - timeoutStarted < 5000);
  assert.equal(plugin.activeChild, null);
  assert.equal(plugin.settings.runtime.activeJob, null);

  const createLogStream = fs.createWriteStream;
  let logStream;
  let bounded;
  try {
    fs.createWriteStream = (...args) => {
      logStream = createLogStream(...args);
      const end = logStream.end.bind(logStream);
      // Make the final flush asynchronous even on fast local filesystems.
      logStream.end = (...endArgs) => {
        setImmediate(() => end(...endArgs));
        return logStream;
      };
      return logStream;
    };
    bounded = await plugin.spawnPaperFlow(
      process.execPath,
      "",
      childRoot,
      [
        "-e",
        "process.stdout.write('token=abcdefghijklmnop\\n' + 'x'.repeat(24000))"
      ],
      { action: "bounded-output", timeoutSeconds: 5 }
    );
    assert.equal(logStream.writableFinished, true, "job completed before the log finished");
  } finally {
    fs.createWriteStream = createLogStream;
  }
  assert.ok(bounded.stdout.length <= 16000);
  const fullLog = fs.readFileSync(bounded.logPath, "utf8");
  assert.match(fullLog, /token=\[REDACTED\]/);
  assert.ok(fullLog.length > 16000);
  assert.equal(
    path.relative(path.join(childRoot, ".paperflow", "logs", "automation"), bounded.logPath).startsWith(".."),
    false
  );

  const binary = await plugin.spawnPaperFlow(
    process.execPath,
    "",
    childRoot,
    ["-e", "process.stdout.write(Buffer.from([0,1,2,3,4,5]))"],
    { action: "binary-output", timeoutSeconds: 5 }
  );
  const binaryLog = fs.readFileSync(binary.logPath, "utf8");
  assert.match(binaryLog, /binary output omitted/);
  assert.ok(!binaryLog.includes("\u0000"));

  const maximum = AutomationPlugin.__test.AUTOMATION_LOG_MAX_BYTES;
  const oversized = await plugin.spawnPaperFlow(
    process.execPath,
    "",
    childRoot,
    ["-e", `process.stdout.write('x'.repeat(${maximum * 2}))`],
    { action: "bounded-log", timeoutSeconds: 10 }
  );
  assert.ok(fs.statSync(oversized.logPath).size <= maximum);

  const activePromise = plugin.spawnPaperFlow(
    process.execPath,
    "",
    childRoot,
    ["-e", "setTimeout(() => {}, 60000)"],
    { action: "cancel-test", timeoutSeconds: 5, gracefulMs: 50 }
  );
  await new Promise((resolve) => setTimeout(resolve, 100));
  await assert.rejects(
    plugin.spawnPaperFlow(
      process.execPath,
      "",
      childRoot,
      ["-e", "process.exit(0)"],
      { action: "overlap", timeoutSeconds: 5 }
    ),
    /already running/
  );
  assert.equal(await plugin.cancelActiveJob("user"), true);
  const cancelled = await activePromise;
  assert.equal(cancelled.cancelled, true);
  assert.equal(cancelled.code, 130);
  assert.equal(plugin.activeChild, null);

  const unloadPromise = plugin.spawnPaperFlow(
    process.execPath,
    "",
    childRoot,
    ["-e", "setTimeout(() => {}, 60000)"],
    { action: "unload-test", timeoutSeconds: 5, gracefulMs: 50 }
  );
  await new Promise((resolve) => setTimeout(resolve, 100));
  plugin.onunload();
  const unloaded = await unloadPromise;
  assert.equal(unloaded.abortReason, "unload");
  assert.equal(plugin.activeChild, null);

  const firstRunPlugin = new AutomationPlugin();
  firstRunPlugin.hasWorkspace = () => false;
  let firstRunOpened = 0;
  firstRunPlugin.openSetupWizard = () => { firstRunOpened++; };
  firstRunPlugin.startAutomation = async () => { throw new Error("Uninitialized vault must not schedule jobs"); };
  await firstRunPlugin.onload();
  await layoutReady();
  assert.equal(firstRunOpened, 1);
  firstRunPlugin.onunload();

  console.log("PaperFlow Automation lifecycle tests passed");
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
