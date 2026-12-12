"use strict";

let options;

function requireCheck(condition, message) {
  if (!condition) throw new Error(message);
}

async function until(read, label, timeout = 30000) {
  const deadline = Date.now() + timeout;
  while (Date.now() < deadline) {
    const value = await read();
    if (value) return value;
    await Zotero.Promise.delay(200);
  }
  throw new Error(`Timed out: ${label}`);
}

async function currentToken() {
  return String(await Zotero.File.getContentsAsync(options.token)).trim();
}

async function attachments(item, suffix) {
  const files = await Zotero.Items.getAsync(item.getAttachments());
  return files.filter(file => file.attachmentFilename?.endsWith(suffix));
}

async function checkPdf(attachment) {
  const bytes = await IOUtils.read(await attachment.getFilePathAsync());
  const buffer = await crypto.subtle.digest("SHA-256", bytes);
  const hash = Array.from(new Uint8Array(buffer), byte => byte.toString(16).padStart(2, "0")).join("");
  requireCheck(hash === options.sha256, "Zotero PDF does not match the original fixture");
}

async function checkMarkdown(item, expectedUid) {
  const files = await attachments(item, ".analysis.md");
  requireCheck(files.length === 1, "Expected one Zotero Markdown attachment");
  const content = await Zotero.File.getContentsAsync(await files[0].getFilePathAsync());
  const fields = content.split(/\r?\n---\r?\n/, 1)[0].split(/\r?\n/);
  requireCheck(fields.includes(`paper_uid: ${expectedUid}`), "Zotero Markdown has the wrong paper UID");
  requireCheck(fields.includes(`analysis_model: ${options.model}`), "Zotero Markdown has the wrong model");
}

async function importFromCore(window, command) {
  const watcher = Components.classes["@mozilla.org/embedcomp/window-watcher;1"]
    .getService(Components.interfaces.nsIWindowWatcher);
  const observer = {
    observe(dialogWindow, topic) {
      if (topic !== "domwindowopened") return;
      dialogWindow.addEventListener("load", () => {
        const doc = dialogWindow.document;
        const dialog = doc.getElementById("commonDialog");
        const message = doc.getElementById("infoBody")?.textContent || "";
        if (!dialog) return;
        if (message.includes("请输入 PaperFlow paper_uid")) {
          doc.getElementById("loginTextbox").value = options.reverseUid;
        } else if (!message.includes("通过 Zotero 公开对象 API 创建或复用条目")) {
          return;
        }
        dialogWindow.setTimeout(() => dialog.getButton("accept").click(), 50);
      }, { once: true });
    },
  };
  watcher.registerNotification(observer);
  try {
    const first = await command("import-core-paper", "PaperFlow 导入论文");
    requireCheck(first.includes("条目已创建") && first.includes("PDF 已导入"), first);
    const item = window.ZoteroPane.getSelectedItems()[0];
    requireCheck(item && !item.isAttachment(), "imported URL paper was not selected");
    await until(async () => (await attachments(item, ".analysis.md")).length === 1, "automatic AI Markdown");
    const second = await command("import-core-paper", "PaperFlow 导入论文");
    requireCheck(second.includes("条目已复用") && second.includes("PDF 已存在"), second);
    requireCheck(window.ZoteroPane.getSelectedItems()[0]?.key === item.key, "repeat import duplicated the item");
    const pdfs = await attachments(item, ".pdf");
    requireCheck(pdfs.length === 1 && (await attachments(item, ".analysis.md")).length === 1,
      "repeat import duplicated an attachment");
    await checkPdf(pdfs[0]);
    await checkMarkdown(item, options.reverseUid);
  } finally {
    watcher.unregisterNotification(observer);
  }
}

async function importIntoCore(window, bridge, command) {
  const item = new Zotero.Item("preprint");
  item.libraryID = Zotero.Libraries.userLibraryID;
  item.setField("title", "PaperFlow arXiv fixture");
  item.setField("date", "2026-01-29");
  item.setField("extra", options.zoteroUid);
  item.setField("url", `https://arxiv.org/abs/${options.zoteroUid.split(":")[1]}`);
  await item.saveTx();
  const pdf = await Zotero.Attachments.importFromFile({
    file: options.pdf, parentItemID: item.id, title: "Fixture PDF", contentType: "application/pdf",
  });
  await checkPdf(pdf);
  await window.ZoteroPane.selectItem(item.id, { noWindowRestore: true, inLibraryRoot: true });
  requireCheck(window.ZoteroPane.getSelectedItems().some(selected => selected.id === item.id), "fixture was not selected");

  bridge.openControlCenter();
  const button = await until(() => [...window.document.querySelectorAll(
    "#paperflow-control-center [data-tab-panel=advanced] button"
  )].find(node => node.textContent === "用 Core 后端分析选中论文"), "Core analysis command");
  window.document.querySelector("#paperflow-control-center [data-tab=advanced]").click();
  button.click();
  await until(async () => {
    const { jobs } = await bridge.jobs();
    const job = jobs.find(value => value.paper_uid === options.zoteroUid && value.kind === "analysis");
    if (!job || ["queued", "running"].includes(job.status)) return false;
    requireCheck(job.status === "completed" && job.provider === "mock", `Core analysis failed: ${job.error || job.status}`);
    return true;
  }, "Core analysis", 60000);
  await until(async () => (await attachments(item, ".analysis.md")).length === 1, "automatic Markdown after selected item analysis");
  await command("attach-ai-markdown", "1 个已是最新");
  await checkMarkdown(item, options.zoteroUid);

  const reader = await Zotero.Reader.open(pdf.id);
  requireCheck(reader?.itemID === pdf.id, "native Reader did not open the PDF");
  const annotation = await Zotero.Annotations.saveFromJSON(pdf, {
    key: Zotero.Utilities.generateObjectKey(),
    type: "highlight",
    text: "Synthetic evidence sentence",
    comment: "PaperFlow native test annotation",
    color: "#ffd400",
    pageLabel: "1",
    sortIndex: "00000|000001|00000",
    position: { pageIndex: 0, rects: [[68, 686, 315, 708]] },
    tags: [],
  });
  requireCheck(annotation?.key, "Reader annotation was not saved");
  return until(async () => {
    try {
      const file = Zotero.File.pathToFile(options.annotationDir);
      file.append(`${annotation.key}.json`);
      const mirrored = JSON.parse(await Zotero.File.getContentsAsync(file));
      return mirrored.paper_uid === options.zoteroUid && mirrored.comment === "PaperFlow native test annotation";
    } catch (_) {
      return false;
    }
  }, "Reader annotation mirror");
}

async function pairingHash(id) {
  requireCheck(id, "device pairing was not stored");
  const bytes = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(id));
  return Array.from(new Uint8Array(bytes), byte => byte.toString(16).padStart(2, "0")).join("");
}

async function verifyRenewal(bridge, token, tokenPref, pairPref, expectedPairingHash) {
  // The background poll can renew before the probe gets control. Compare
  // against the pairing witnessed in the first process, including in that case.
  const pairing = bridge.get(pairPref, "");
  requireCheck(token && bridge.get(tokenPref, "") && await pairingHash(pairing) === expectedPairingHash,
    "previous device pairing was not persisted");
  requireCheck((await bridge.status()).connected, "Core restart authentication failed");
  requireCheck(bridge.get(tokenPref, "") === token && bridge.get(pairPref, "") === pairing,
    "session renewal did not keep the same pairing");
  return { ok: true, sessionRenewed: true, samePairing: true };
}

async function run() {
  requireCheck(Zotero.File.pathToFile(Zotero.DataDirectory.dir).equals(Zotero.File.pathToFile(options.data)),
    "unexpected Zotero library data directory");
  if (Zotero.isMac) {
    requireCheck(Services.startup.wasSilentlyStarted, "macOS native test requires silent startup");
    requireCheck(!Services.wm.getMostRecentWindow("Update:Elevation"), "macOS update elevation window appeared");
  }
  const { AddonManager } = ChromeUtils.importESModule("resource://gre/modules/AddonManager.sys.mjs");
  if (options.phase === "workflow") {
    const localFile = Zotero.File.pathToFile(options.xpi);
    const install = await AddonManager.getInstallForFile(localFile);
    await install.install();
  }
  requireCheck((await AddonManager.getAddonByID(options.addonId))?.isActive, "PaperFlow add-on is inactive");
  const bridge = await until(() => Zotero.PaperFlowPreferences, "PaperFlow preferences bridge");
  const tokenPref = "extensions.paperflow-zotero.coreToken";
  const pairPref = "extensions.paperflow-zotero.pairingId";
  const token = await currentToken();
  // During renewal the bridge can be ready while the headless window is
  // still opening. An early quit request can be lost during that startup.
  const window = await until(() => {
    const win = Zotero.getMainWindow();
    return win?.ZoteroPane && win.document.readyState === "complete" && win;
  }, "Zotero headless window");
  if (options.phase === "renewal") {
    return verifyRenewal(bridge, token, tokenPref, pairPref, options.pairingHash);
  }

  const alerts = [];
  const originalAlert = Zotero.alert;
  Zotero.alert = (owner, title, message) => {
    if (title === "PaperFlow") alerts.push(String(message));
    else return originalAlert.call(Zotero, owner, title, message);
  };
  const command = async (name, expected) => {
    const node = await until(() => window.document.getElementById(`paperflow-zotero-${name}`), name);
    const before = alerts.length;
    node.dispatchEvent(new window.Event("command", { bubbles: true }));
    return until(() => alerts.slice(before).find(message => message.includes(expected)), name);
  };
  try {
    requireCheck((await bridge.connect(options.core, token)).connected, "Core pairing failed");
    const paired = await pairingHash(bridge.get(pairPref, ""));
    bridge.set("extensions.paperflow-zotero.analysisTarget", "both");
    bridge.set("extensions.paperflow-zotero.analysisProfile", "full_analysis");
    bridge.changed();
    await importIntoCore(window, bridge, command);
    await importFromCore(window, command);
    return { ok: true, zoteroVersion: Zotero.version, paired: true, analyzed: true, model: options.model,
      pairingHash: paired, annotationMirrored: true, importedAndReused: true };
  } finally {
    Zotero.alert = originalAlert;
  }
}

async function quitProbe(result) {
  const { nsIAppStartup, nsIFile } = Components.interfaces;
  const app = Services.startup;
  if (options.phase === "renewal" && result.ok && result.sessionRenewed && result.samePairing &&
      Zotero.isMac && app.wasSilentlyStarted) {
    // A restored reader can still be initializing after the document loads.
    // Allow it to settle before requesting shutdown of this test instance.
    await Promise.race([Zotero.uiReadyPromise, Zotero.Promise.delay(10000)]);
    const profile = Services.dirsvc.get("ProfD", nsIFile);
    const marker = profile.clone();
    marker.append(".paperflow-native-e2e");
    if (profile.equals(Zotero.File.pathToFile(optionsPath).parent) && marker.exists() && marker.isFile()) {
      // eAttemptQuit can be vetoed by a restored tab without any visible UI.
      // Only this disposable second launch can request toolkit shutdown after
      // a veto. The runner still requires exit code zero and a fresh report.
      Zotero.Promise.delay(5000).then(() => app.quit(nsIAppStartup.eForceQuit));
    }
  }
  app.quit(nsIAppStartup.eAttemptQuit);
}

function startup() {
  Zotero.initializationPromise.then(async () => {
    options = JSON.parse(await Zotero.File.getContentsAsync(optionsPath));
    return run();
  }).catch(error => ({ ok: false, error: String(error.message || error), stack: String(error.stack || "") }))
    .then(async result => {
      try {
        await Zotero.File.putContentsAsync(options.report, JSON.stringify(result));
      } finally {
        Services.tm.dispatchToMainThread(() => { void quitProbe(result); });
      }
    });
}

function shutdown() {}
function install() {}
function uninstall() {}
