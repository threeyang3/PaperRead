"use strict";

const {
  Plugin,
  PluginSettingTab,
  Setting,
  Notice,
  Platform,
  ItemView,
  Modal,
  setIcon,
  parseYaml
} = require("obsidian");
const { spawn } = require("child_process");
const { StringDecoder } = require("node:string_decoder");
const fs = require("fs");
const http = require("node:http");
const path = require("path");
const os = require("node:os");

const WINDOWS_VAULT_PYTHON = ".paperflow/.venv/Scripts/python.exe";
const POSIX_VAULT_PYTHON = ".paperflow/.venv/bin/python";

function installedVaultPython(root, relativePath, platform) {
  const nativePath = platform === "win32" ? WINDOWS_VAULT_PYTHON : POSIX_VAULT_PYTHON;
  const relative = String(relativePath || "").replaceAll("\\", "/");
  const custom = relative && ![WINDOWS_VAULT_PYTHON, POSIX_VAULT_PYTHON].includes(relative);
  for (const candidate of custom ? [relative, nativePath] : [nativePath]) {
    const file = path.resolve(root, candidate);
    const inside = path.relative(root, file);
    if (inside && inside !== ".." && !inside.startsWith(".." + path.sep) &&
        !path.isAbsolute(inside) && fs.statSync(file, { throwIfNoEntry: false })?.isFile()) return file;
  }
  return "";
}

function resolveWorkspacePython(root, settings, platform = process.platform) {
  const configured = String(settings.pythonExecutable || "python");
  // An old absolute interpreter path can go stale when a vault moves. A
  // working explicit interpreter or a command selected via PATH takes priority.
  const absolute = path.posix.isAbsolute(configured) || path.win32.isAbsolute(configured);
  if (settings.preferVaultPython === false &&
      (!absolute || fs.statSync(configured, { throwIfNoEntry: false })?.isFile())) return configured;
  return installedVaultPython(root, settings.pythonRelativePath, platform) || configured;
}

function windowsProcessTreeCommand(pid) {
  const value = Number(pid);
  if (!Number.isSafeInteger(value) || value <= 0) {
    throw new Error("Refusing to terminate an invalid child PID");
  }
  return {
    command: "taskkill",
    args: ["/PID", String(value), "/T", "/F"]
  };
}

const AUTOMATION_LOG_MAX_BYTES = 1024 * 1024;
const SENSITIVE_LOG_KEY = /^(?:authorization|cookie|set-cookie|password|secret|token|api[_-]?key|.*_(?:api_key|token|password|secret))$/i;

function redactStructuredLog(value) {
  if (Array.isArray(value)) return value.map(redactStructuredLog);
  if (!value || typeof value !== "object") return value;
  return Object.fromEntries(
    Object.entries(value).map(([key, item]) => [
      key,
      SENSITIVE_LOG_KEY.test(key) ? "[REDACTED]" : redactStructuredLog(item)
    ])
  );
}

function redactAutomationLog(value) {
  let text = String(value ?? "");
  const trimmed = text.trim();
  if ((trimmed.startsWith("{") && trimmed.endsWith("}")) ||
      (trimmed.startsWith("[") && trimmed.endsWith("]"))) {
    try {
      text = JSON.stringify(redactStructuredLog(JSON.parse(trimmed)));
    } catch {
      // Command output is frequently JSON-adjacent rather than valid JSON.
    }
  }
  return text
    .replace(/\b(?:set-cookie|cookie|authorization)\s*[:=]\s*[^\r\n]*/gi, (match) => {
      const separator = match.match(/^([^:=]+[:=])/);
      return `${separator ? separator[1] : "header:"} [REDACTED]`;
    })
    .replace(
      /\b([A-Z][A-Z0-9_]*(?:API_KEY|TOKEN|PASSWORD|SECRET))\s*=\s*(?:"[^"\r\n]*"|'[^'\r\n]*'|[^\s,;]+)/gi,
      "$1=[REDACTED]"
    )
    .replace(
      /("(?:authorization|api[_-]?key|token|cookie|password|secret)"\s*:\s*)"[^"\r\n]*"/gi,
      '$1"[REDACTED]"'
    )
    .replace(
      /('(?:authorization|api[_-]?key|token|cookie|password|secret)'\s*:\s*)'[^'\r\n]*'/gi,
      "$1'[REDACTED]'"
    )
    .replace(
      /(\b(?:authorization|api[_-]?key|token|cookie|password|secret)\b\s*[:=]\s*)(?:"[^"\r\n]*"|'[^'\r\n]*'|[^\s,;]+)/gi,
      "$1[REDACTED]"
    )
    .replace(/\bBearer\s+[A-Za-z0-9._~+/=-]+/gi, "Bearer [REDACTED]");
}

function automationLogText(chunk) {
  const buffer = Buffer.isBuffer(chunk) ? chunk : Buffer.from(String(chunk ?? ""), "utf8");
  const sample = buffer.subarray(0, Math.min(buffer.length, 4096));
  let controls = 0;
  for (const byte of sample) {
    if (byte === 0 || (byte < 9 || (byte > 13 && byte < 32))) controls += 1;
  }
  if (sample.length && (sample.includes(0) || controls / sample.length > 0.08)) {
    return `[binary output omitted: ${buffer.length} bytes]\n`;
  }
  return redactAutomationLog(buffer.toString("utf8"));
}

function createAutomationLogRedactor() {
  const decoder = new StringDecoder("utf8");
  let pending = "";
  let discardingSensitiveLine = false;
  const maximumPending = 8192;
  return {
    push(chunk) {
      const buffer = Buffer.isBuffer(chunk) ? chunk : Buffer.from(String(chunk ?? ""), "utf8");
      const sample = buffer.subarray(0, Math.min(buffer.length, 4096));
      if (sample.includes(0)) {
        pending = "";
        decoder.end();
        return automationLogText(buffer);
      }
      let incoming = decoder.write(buffer);
      if (discardingSensitiveLine) {
        const newline = incoming.indexOf("\n");
        if (newline < 0) return "";
        discardingSensitiveLine = false;
        incoming = incoming.slice(newline + 1);
      }
      pending += incoming;
      const boundary = pending.lastIndexOf("\n");
      if (boundary < 0) {
        if (pending.length <= maximumPending) return "";
        if (/\b(?:set-cookie|cookie|authorization|password|secret|token|api[_-]?key)\b/i.test(pending)) {
          const safe = redactAutomationLog(pending);
          pending = "";
          discardingSensitiveLine = true;
          return safe;
        }
        const emit = pending.slice(0, pending.length - 512);
        pending = pending.slice(-512);
        return emit;
      }
      const complete = pending.slice(0, boundary + 1);
      pending = pending.slice(boundary + 1);
      return redactAutomationLog(complete);
    },
    flush() {
      const complete = redactAutomationLog(pending + decoder.end());
      pending = "";
      return complete;
    }
  };
}

function redactCommandArguments(argumentsList) {
  const sensitive = /^(?:--body|--selected-text|--token|--secret|--cookie|--authorization|--api[_-]?key|--password)$/i;
  const output = [];
  for (let index = 0; index < argumentsList.length; index += 1) {
    const value = String(argumentsList[index]);
    const equals = value.indexOf("=");
    if (equals > 0 && sensitive.test(value.slice(0, equals))) {
      output.push(`${value.slice(0, equals)}=[REDACTED]`);
    } else if (sensitive.test(value)) {
      output.push(value);
      if (index + 1 < argumentsList.length) {
        output.push("[REDACTED]");
        index += 1;
      }
    } else {
      output.push(value);
    }
  }
  return output;
}

async function terminateProcessTree(
  child,
  {
    gracefulMs = 1500,
    force = true,
    platform = process.platform,
    spawnImpl = spawn
  } = {}
) {
  if (!child || !Number.isSafeInteger(Number(child.pid)) || Number(child.pid) <= 0) {
    return { status: "not-running" };
  }
  if (child.exitCode !== null || child.signalCode !== null) {
    return { status: "already-exited", pid: Number(child.pid) };
  }
  const pid = Number(child.pid);
  try {
    child.kill("SIGTERM");
  } catch {
    // The process may have exited between the state check and signal.
  }
  await new Promise((resolve) => {
    if (child.exitCode !== null || child.signalCode !== null) {
      resolve();
      return;
    }
    const timer = setTimeout(resolve, Math.max(0, Number(gracefulMs) || 0));
    child.once("close", () => {
      clearTimeout(timer);
      resolve();
    });
  });
  if (
    !force ||
    child.exitCode !== null ||
    child.signalCode !== null
  ) {
    return { status: "terminated", pid };
  }
  if (platform === "win32") {
    const command = windowsProcessTreeCommand(pid);
    await new Promise((resolve) => {
      const killer = spawnImpl(command.command, command.args, {
        shell: false,
        windowsHide: true,
        stdio: "ignore"
      });
      killer.once("error", resolve);
      killer.once("close", resolve);
    });
  } else {
    try {
      process.kill(-pid, "SIGKILL");
    } catch {
      try {
        child.kill("SIGKILL");
      } catch {
        // The child is already gone.
      }
    }
  }
  return { status: "forced", pid };
}

function safePaperId(value) {
  const result = String(value || "").replace(":", "_");
  if (!/^[A-Za-z0-9._-]+$/.test(result)) {
    throw new Error("The active note has an unsafe paper_uid");
  }
  return result;
}

async function ensureMarkdown(app, filePath, content) {
  const normalized = filePath.replaceAll("\\", "/");
  let file = app.vault.getAbstractFileByPath(normalized);
  if (file) return file;
  const parent = normalized.split("/").slice(0, -1).join("/");
  if (parent) await app.vault.adapter.mkdir(parent).catch(() => {});
  return app.vault.create(normalized, content);
}

async function openReadingWorkspace(app, options = {}) {
  const paper = app.workspace.getActiveFile();
  if (!paper || paper.extension !== "md") {
    throw new Error("Open a generated PaperFlow paper note first");
  }
  const metadata = app.metadataCache.getFileCache(paper)?.frontmatter || {};
  if (metadata.type !== "paper" || !metadata.paper_uid || !metadata.paper_pdf_path) {
    throw new Error("The active note is not a PaperFlow paper with a local PDF");
  }
  const paperId = safePaperId(metadata.paper_uid);
  const year = String(metadata.paper_year || "Unclassified");
  const pdf = app.vault.getAbstractFileByPath(String(metadata.paper_pdf_path));
  if (!pdf) throw new Error(`Local PDF is missing: ${metadata.paper_pdf_path}`);

  const annotationPath = String(
    options.annotationPath || `60 Annotations/${paperId}/index.md`
  ).replaceAll("\\", "/");
  const reviewPath = `60 Reviews/${year}/${paperId}.review.md`;
  const communityPath = `70 Community/${year}/${paperId}.community.md`;
  const annotation = await ensureMarkdown(
    app,
    annotationPath,
    `---\ntype: paperflow-annotation-index-note\npaper_uid: ${metadata.paper_uid}\n---\n\n# 标注\n\nPDF++ 复制的标注链接可粘贴到这里；正式标注由 PaperFlow 命令同步。\n`
  );
  const review = await ensureMarkdown(
    app,
    reviewPath,
    `---\ntype: paperflow-user-paper-review\nschema_version: 1\nreview_id: review-${paperId}\npaper_uid: ${metadata.paper_uid}\nrating:\ncreated_at:\nupdated_at:\n---\n\n## 摘要\n\n## 优点\n\n## 局限\n\n## 问题\n\n## 复现笔记\n\n## 结论\n`
  );
  const community = await ensureMarkdown(
    app,
    communityPath,
    `---\ntype: paperflow-community-note\npaper_uid: ${metadata.paper_uid}\ncommunity_count: 0\n---\n\n# 社区观点\n\n> 社区订阅是只读缓存，不会写入个人标注或个人评审。\n`
  );

  const existingLeaf = file => app.workspace.getLeavesOfType?.(
    file.extension === "pdf" ? "pdf" : "markdown"
  )?.find(leaf => leaf.view?.file?.path === file.path);
  const pdfLeaf = existingLeaf(pdf) || app.workspace.getLeaf("split", "vertical");
  // PDF++ can leave openFile pending while its viewer loads. Open the other
  // panes immediately and bound the wait so the reading command stays usable.
  const pdfOpening = Promise.resolve(pdfLeaf.openFile(pdf)).then(
    () => ({ ready: true }), error => ({ error })
  );
  const annotationLeaf = existingLeaf(annotation) || app.workspace.getRightLeaf(false);
  if (!annotationLeaf) throw new Error("Unable to create the annotation leaf");
  await annotationLeaf.openFile(annotation);
  const reviewLeaf = existingLeaf(review) || app.workspace.createLeafBySplit(pdfLeaf, "horizontal");
  await reviewLeaf.openFile(review);
  const communityLeaf = existingLeaf(community) || app.workspace.getRightLeaf(true);
  if (!communityLeaf) throw new Error("Unable to create the Community leaf");
  await communityLeaf.openFile(community);
  await app.workspace.revealLeaf(annotationLeaf);
  await app.workspace.revealLeaf(communityLeaf);
  await app.workspace.revealLeaf(pdfLeaf);
  app.workspace.setActiveLeaf(pdfLeaf, { focus: true });
  let pdfTimer;
  const pdfState = await Promise.race([
    pdfOpening,
    new Promise(resolve => {
      pdfTimer = setTimeout(() => resolve({ ready: false }), options.pdfLoadTimeoutMs ?? 5000);
    })
  ]);
  clearTimeout(pdfTimer);
  if (pdfState.error) throw pdfState.error;
  return {
    paper: paper.path,
    pdf: pdf.path,
    annotation: annotation.path,
    review: review.path,
    community: community.path,
    ...(pdfState.ready ? {} : { pdfLoading: true })
  };
}

const DEFAULT_TIME_ZONE = "Asia/Shanghai";
const CONTROL_VIEW_TYPE = "paperflow-control-center";
const PROPERTY_LABEL_STYLE_ID = "paperflow-property-labels-zh";
const PAPER_PROPERTY_LABELS_ZH = Object.freeze({
  type: "类型",
  title: "标题",
  aliases: "别名",
  tags: "标签",
  schema_version: "数据架构版本",
  system_template_version: "模板版本",
  system_pipeline_version: "流程版本",
  system_content_hash: "内容校验值",
  system_error: "系统错误",
  system_import_method: "导入方式",
  system_imported_at: "导入时间",
  system_last_synced_at: "最近同步时间",
  system_requires_manual_review: "需要人工审核",
  paper_uid: "论文唯一标识",
  paper_title: "论文标题",
  paper_title_display: "显示标题",
  paper_authors: "作者",
  paper_first_author: "第一作者",
  paper_year: "年份",
  paper_source: "来源",
  paper_arxiv_id: "arXiv 编号",
  paper_arxiv_version: "arXiv 版本",
  paper_doi: "DOI",
  paper_submitted_date: "提交日期",
  paper_updated_date: "更新日期",
  paper_published_venue: "发表场所",
  paper_primary_category: "主要分类",
  paper_categories: "分类",
  paper_abstract: "摘要",
  paper_pdf_url: "PDF 链接",
  paper_abs_url: "摘要页链接",
  paper_pdf_path: "本地 PDF",
  paper_project_url: "项目主页",
  paper_code_url: "代码链接",
  paper_dataset_url: "数据集链接",
  paper_has_code: "有开源代码",
  paper_has_dataset: "有公开数据集",
  paper_has_project_page: "有项目主页",
  ai_analysis_status: "AI 分析状态",
  ai_analysis_provider: "AI 提供方",
  ai_analysis_model: "AI 模型",
  ai_analysis_profile: "AI 分析配置",
  ai_analysis_prompt_version: "Prompt 版本",
  ai_analyzed_at: "AI 分析时间",
  ai_summary_short: "简短总结",
  ai_recommendation: "阅读建议",
  ai_relevance_score: "相关性评分",
  ai_relevance_reason: "相关性依据",
  ai_topic_primary: "主要主题",
  ai_topics: "主题",
  ai_topic_links: "主题双链",
  ai_method_links: "方法双链",
  ai_dataset_links: "数据集双链",
  paper_cites: "已验证引用",
  paper_citation_ids: "外部引用标识",
  ai_related_papers: "语义相关论文",
  ai_method_family: "方法类别",
  ai_task_types: "任务类型",
  ai_robot_platforms: "机器人平台",
  ai_datasets: "数据集",
  ai_baselines: "对比基线",
  ai_code_level: "代码开放程度",
  ai_math_level: "数学难度",
  ai_difficulty: "阅读难度",
  ai_estimated_reading_priority: "建议阅读优先级",
  ai_novelty_score: "创新性评分",
  ai_novelty_confidence: "创新性置信度",
  ai_novelty_reason: "创新性依据",
  ai_completeness_score: "完成度评分",
  ai_completeness_confidence: "完成度置信度",
  ai_completeness_reason: "完成度依据",
  ai_reproducibility_score: "可复现性评分",
  ai_reproducibility_confidence: "可复现性置信度",
  ai_reproducibility_reason: "可复现性依据",
  ai_overall_score: "综合评分",
  ai_overall_confidence: "综合置信度",
  user_added_tags: "用户标签",
  user_favorite: "收藏",
  user_priority: "优先级",
  user_rating: "个人评分",
  user_reading_status: "阅读状态",
  user_learning_status: "学习状态",
  user_reproduction_status: "复现状态",
  user_last_read_at: "最近阅读时间",
  user_next_review_at: "下次复习时间"
});

function workspaceClock(now = new Date(), timeZone = DEFAULT_TIME_ZONE) {
  let parts;
  try {
    parts = new Intl.DateTimeFormat("en-CA", {
      timeZone,
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
      hourCycle: "h23"
    }).formatToParts(now);
  } catch (error) {
    throw new Error(`Invalid Workspace timezone: ${timeZone}`, { cause: error });
  }
  const values = Object.fromEntries(parts.map((part) => [part.type, part.value]));
  return {
    date: `${values.year}-${values.month}-${values.day}`,
    time: `${values.hour}:${values.minute}:${values.second}`,
    minutes: Number(values.hour) * 60 + Number(values.minute)
  };
}

function parseLocalTime(value) {
  const match = /^([01]\d|2[0-3]):([0-5]\d)$/.exec(String(value || ""));
  if (!match) throw new Error(`无效的每日时间：${value}`);
  return Number(match[1]) * 60 + Number(match[2]);
}

function shouldRunDaily(settings, now = new Date()) {
  const clock = workspaceClock(now, settings.timezone || DEFAULT_TIME_ZONE);
  return {
    due:
      Boolean(settings.catchUpDailyAfterStartup) &&
      clock.minutes >= parseLocalTime(settings.dailyLocalTime) &&
      settings.runtime.lastDailyDate !== clock.date,
    clock
  };
}

function jobArguments(kind) {
  if (kind === "inbox") return ["-m", "paperflow.cli", "inbox"];
  if (kind === "daily") return ["-m", "paperflow.cli", "daily"];
  if (kind === "source-sync") {
    return ["-m", "paperflow.cli", "source", "sync", "--all"];
  }
  if (kind === "publish-auto") {
    return [
      "-m", "paperflow.cli", "publish", "auto",
      "--push", "--confirm-automation"
    ];
  }
  if (kind === "update-auto") {
    return ["-m", "paperflow.cli", "update", "auto"];
  }
  throw new Error(`未知 PaperFlow 作业：${kind}`);
}

function intervalDue(lastAt, intervalMinutes, now = Date.now()) {
  const interval = Math.max(1, Number(intervalMinutes) || 1) * 60 * 1000;
  const previous = Date.parse(String(lastAt || ""));
  return !Number.isFinite(previous) || now - previous >= interval;
}

function isInboxRequestPath(value) {
  const normalized = String(value || "").replaceAll("\\", "/");
  return (
    normalized.startsWith("50 Inbox/Paper Requests/") &&
    normalized.toLowerCase().endsWith(".md")
  );
}

function cleanText(value, label, maximum = 300) {
  const result = String(value || "").trim();
  if (!result) throw new Error(`${label}不能为空。`);
  if (result.length > maximum || /[\u0000-\u001f\u007f]/.test(result)) {
    throw new Error(`${label}包含无效字符或过长。`);
  }
  return result;
}

function beijingClock(now = new Date()) {
  return workspaceClock(now, DEFAULT_TIME_ZONE);
}

function workspaceTimezoneFromYaml(content) {
  const match = /^timezone:\s*([^#\r\n]+?)\s*(?:#.*)?$/m.exec(String(content || ""));
  if (!match) {
    throw new Error("`.paperflow/workspace.yaml` is missing the top-level timezone");
  }
  const timeZone = match[1].trim().replace(/^(["'])(.*)\1$/, "$2");
  workspaceClock(new Date(0), timeZone);
  return timeZone;
}

function boundedMultiline(value, label, maximum = 12000) {
  const result = String(value || "");
  if (result.length > maximum || /[\u0000\u000b\u000c\u000e-\u001f\u007f]/.test(result)) {
    throw new Error(`${label}包含无效字符或过长。`);
  }
  return result;
}

const PDF_PLUS_SELECTION_COMMAND = "pdf-plus:copy-link-to-selection";
const ANNOTATION_KINDS = new Set(["highlight", "passage-comment", "question", "critique"]);
const ANNOTATION_MOTIVATIONS = Object.freeze({
  highlight: "highlighting",
  "passage-comment": "commenting",
  question: "questioning",
  critique: "assessing"
});

function parsePdfAnnotationLink(value) {
  const raw = String(value || "").trim().replaceAll("&amp;", "&");
  const match = /^\[\[([^#|\]]+\.pdf)#([^|\]]+)(?:\|[^\]]*)?\]\]$/i.exec(raw);
  if (!match) throw new Error("需要指向 PDF 页码的 Obsidian 链接。");
  const query = new URLSearchParams(match[2]);
  const page = Number(query.get("page"));
  if (!Number.isInteger(page) || page < 1) throw new Error("PDF 链接缺少有效页码。");
  const selection = query.get("selection") || "";
  if (selection && !/^\d+,\d+,\d+,\d+$/.test(selection)) {
    throw new Error("PDF++ selection 必须是四个整数；不会把文本伪造成选区。");
  }
  const color = selection ? String(query.get("color") || "") : "";
  if (color && !/^[A-Za-z0-9_-]{1,64}$/.test(color)) throw new Error("PDF++ 颜色无效。");
  return { raw, path: match[1].replaceAll("\\", "/"), page, selection, color };
}

function nativePdfPageLink(pdfPath, page = 1) {
  const normalized = String(pdfPath || "").replaceAll("\\", "/");
  const number = Math.max(1, Math.trunc(Number(page) || 1));
  return `[[${normalized}#page=${number}]]`;
}

function annotationPayload(context, values = {}) {
  const parsed = parsePdfAnnotationLink(
    String(values.pdfLink || "").trim() || nativePdfPageLink(context.pdfPath, values.page)
  );
  if (parsed.path !== String(context.pdfPath).replaceAll("\\", "/")) {
    throw new Error("标注链接必须指向当前 PaperFlow 论文的 PDF 版本。");
  }
  const kind = String(values.kind || "highlight");
  if (!ANNOTATION_KINDS.has(kind)) throw new Error(`未知标注类型：${kind}`);
  return {
    paperUid: context.paperUid,
    pdfLink: parsed.raw,
    pdfVersion: Math.max(1, Math.trunc(Number(context.pdfVersion) || 1)),
    kind,
    motivation: ANNOTATION_MOTIVATIONS[kind],
    selectedText: String(values.selectedText || "").trim(),
    body: String(values.body || "").trim()
  };
}

function paperContextFromFrontmatter(frontmatter, pdfPath = "") {
  const data = frontmatter || {};
  if (data.type !== "paper" || !data.paper_uid || !data.paper_pdf_path) return null;
  const expected = String(data.paper_pdf_path).replaceAll("\\", "/");
  if (pdfPath && expected !== String(pdfPath).replaceAll("\\", "/")) return null;
  const version = Number(String(data.paper_arxiv_version || "1").replace(/^v/i, ""));
  return {
    paperUid: String(data.paper_uid),
    pdfPath: expected,
    pdfVersion: Number.isInteger(version) && version >= 1 ? version : 1
  };
}

function activePaperContext(app, requestedFile = null) {
  const active = requestedFile || app.workspace.getActiveFile?.();
  if (!active) throw new Error("请先打开 PaperFlow 论文笔记或对应 PDF。");
  if (active.extension === "md") {
    const data = app.metadataCache.getFileCache(active)?.frontmatter;
    const context = paperContextFromFrontmatter(data);
    if (context) return context;
    if (data?.type === "paper-ai-analysis" && typeof data.paper_hub === "string") {
      const hub = app.vault.getAbstractFileByPath(data.paper_hub);
      const linked = hub && paperContextFromFrontmatter(app.metadataCache.getFileCache(hub)?.frontmatter);
      if (linked && linked.paperUid === data.paper_uid) return linked;
    }
  }
  if (active.extension === "pdf") {
    for (const file of app.vault.getMarkdownFiles?.() || []) {
      const context = paperContextFromFrontmatter(
        app.metadataCache.getFileCache(file)?.frontmatter,
        active.path
      );
      if (context) return context;
    }
  }
  throw new Error("当前文件没有可验证的 PaperFlow paper_uid 与版本化 PDF 路径。");
}

async function copyPdfPlusSelectionLink(app, pdfPath, clipboard = globalThis.navigator?.clipboard) {
  const manager = app.commands;
  const execute = manager?.executeCommandById;
  const registered = manager?.commands;
  if (typeof execute !== "function" || (registered && !registered[PDF_PLUS_SELECTION_COMMAND])) {
    return { ok: false, reason: "command-unavailable" };
  }
  if (!clipboard || typeof clipboard.readText !== "function") {
    return { ok: false, reason: "clipboard-unavailable" };
  }
  try {
    const invoked = await Promise.resolve(execute.call(manager, PDF_PLUS_SELECTION_COMMAND));
    if (invoked === false) return { ok: false, reason: "command-rejected" };
    await new Promise((resolve) => globalThis.setTimeout(resolve, 50));
    const raw = await clipboard.readText();
    const parsed = parsePdfAnnotationLink(raw);
    if (!parsed.selection || parsed.path !== String(pdfPath).replaceAll("\\", "/")) {
      return { ok: false, reason: "no-current-selection" };
    }
    return { ok: true, link: parsed.raw };
  } catch (error) {
    return { ok: false, reason: "adapter-error", error: String(error?.message || error) };
  }
}

function safeName(value, label = "名称") {
  const result = cleanText(value, label, 80);
  if (!/^[A-Za-z0-9._-]+$/.test(result)) {
    throw new Error(`${label}只能包含字母、数字、点、下划线和连字符。`);
  }
  return result;
}

function githubUrl(value) {
  const parsed = new URL(cleanText(value, "GitHub URL", 500));
  const parts = parsed.pathname.split("/").filter(Boolean);
  if (
    parsed.protocol !== "https:" ||
    parsed.hostname.toLowerCase() !== "github.com" ||
    parsed.username ||
    parsed.password ||
    parsed.search ||
    parsed.hash ||
    parts.length !== 2
  ) {
    throw new Error("请输入 https://github.com/<owner>/<repository> 格式的链接。");
  }
  const repository = parts[1].endsWith(".git")
    ? parts[1].slice(0, -4)
    : parts[1];
  if (!repository) throw new Error("GitHub 仓库名不能为空。");
  return `https://github.com/${parts[0]}/${repository}.git`;
}

function optionalHttpsUrl(value, label) {
  const raw = String(value || "").trim();
  if (!raw) return "";
  const parsed = new URL(raw);
  if (
    parsed.protocol !== "https:" ||
    !parsed.hostname ||
    parsed.username ||
    parsed.password ||
    parsed.search ||
    parsed.hash
  ) {
    throw new Error(`${label}必须是不含凭证、查询或锚点的 HTTPS URL。`);
  }
  return parsed.toString();
}

function branchName(value) {
  const result = cleanText(value, "Git 分支", 120);
  if (
    !/^[A-Za-z0-9._/-]+$/.test(result) ||
    result.includes("..") ||
    result.startsWith("/") ||
    result.endsWith("/")
  ) {
    throw new Error("Git 分支名称无效。");
  }
  return result;
}

const AI_PROFILE_OPTIONS = [
  ["triage", "Triage"],
  ["full_analysis", "Full analysis"],
  ["fallback_analysis", "Fallback"],
  ["api_analysis", "API analysis"],
  ["reanalysis", "Reanalysis"]
];

const WEB_ANALYSIS_PROVIDERS = [
  ["chatgpt-web", "ChatGPT"], ["gemini-web", "Gemini"], ["deepseek-web", "DeepSeek"]
];

function webProviderName(value) {
  if (!WEB_ANALYSIS_PROVIDERS.some(([provider]) => provider === value)) {
    throw new Error(text("请选择网页 AI", "Select a web AI provider"));
  }
  return value;
}

function aiProviderOptions() {
  return [
    ["codex", "Codex"],
    ["claude", "Claude Code"],
    ["openai-api", text("OpenAI 兼容 API", "OpenAI-compatible API")],
    ["mock", text("Mock（测试）", "Mock (test)")]
  ];
}

function profileName(value) {
  const result = String(value || "");
  if (!AI_PROFILE_OPTIONS.some(([profile]) => profile === result)) {
    throw new Error(`未知 AI profile：${result}`);
  }
  return result;
}

function providerName(value) {
  const result = String(value || "");
  if (!aiProviderOptions().some(([provider]) => provider === result)) {
    throw new Error(`未知 AI provider：${result}`);
  }
  return result;
}

function controlCommands(action, payload = {}) {
  switch (action) {
    case "onboard-plan":
      return [["workspace", "onboard", "--vault", cleanText(payload.vault, "Vault", 4096)]];
    case "onboard-apply":
      return [["workspace", "onboard", "--vault", cleanText(payload.vault, "Vault", 4096),
        "--apply", "--confirm-digest", cleanText(payload.digest, "Preview digest", 64)]];
    case "core-start":
      return [["zotero", "service", "start", "--vault", cleanText(payload.vault, "Vault", 4096)]];
    case "onboard-form":
      return [["workspace", "onboard", "--vault", cleanText(payload.vault, "Vault", 4096), "--prepare-form"]];
    case "onboard-core":
      return [["workspace", "onboard", "--vault", cleanText(payload.vault, "Vault", 4096), "--check-core"]];
    case "status":
      return [["status"]];
    case "doctor":
      return [["doctor"]];
    case "health":
      return [["health"]];
    case "inbox":
      return [["inbox"]];
    case "daily":
      return [["daily"]];
    case "discover":
      return [["discover"]];
    case "paper-add": {
      const value = cleanText(payload.value, "论文链接或 ID", 1000);
      const priority = Math.min(5, Math.max(1, Number(payload.priority) || 3));
      return [[
        "paper", "add", value, "--priority", String(priority),
        payload.ai === false ? "--no-ai" : "--ai"
      ]];
    }
    case "paper-analyze": {
      const paperUid = cleanText(payload.paperUid, "Paper UID", 300);
      const provider = payload.provider || "configured";
      const command = ["paper", "analyze", paperUid];
      if (provider !== "configured") command.push("--provider", providerName(provider));
      return [command];
    }
    case "web-prepare":
      if (payload.allowPdfUpload !== true) throw new Error(text("请确认此论文的 PDF 上传许可", "Confirm PDF upload permission for this paper"));
      return [["paper", "analyze", cleanText(payload.paperUid, "Paper UID", 300),
        "--web-prepare", webProviderName(payload.provider), "--allow-pdf-upload", "--gpt-pro"]];
    case "import-web-result":
      return [["paper", "import-web-result",
        ...(payload.checkHandoff ? ["--check-handoff"] : []),
        ...(payload.repository ? ["--write-to-readpaper", cleanText(payload.repository, "Repository", 4096)] : []), "--", cleanText(payload.resultFile, "Result JSON", 4096)]];
    case "readpaper-retry":
      return [["readpaper", "retry-writebacks", "--repository", cleanText(payload.repository, "ReadPaper", 4096),
        "--vault", cleanText(payload.vault, "Vault", 4096), "--summary"]];
    case "readpaper-sync":
      return [["readpaper", "sync", "--repository", cleanText(payload.repository, "ReadPaper", 4096),
        "--vault", cleanText(payload.vault, "Vault", 4096)]];
    case "readpaper-auto-enable":
      return [["readpaper", "auto-sync", "enable", "--repository", cleanText(payload.repository, "ReadPaper", 4096),
        "--provider", webProviderName(payload.provider), "--vault", cleanText(payload.vault, "Vault", 4096), "--summary"]];
    case "readpaper-auto-pause":
    case "readpaper-auto-status":
      return [["readpaper", "auto-sync", action === "readpaper-auto-pause" ? "pause" : "status",
        "--vault", cleanText(payload.vault, "Vault", 4096), "--summary"]];
    case "readpaper-health":
      return [["readpaper", "health", "--vault", cleanText(payload.vault, "Vault", 4096), "--summary"]];
    case "readpaper-recheck":
      return [["readpaper", "recheck", cleanText(payload.paperUid, "Paper UID", 300), "--vault", cleanText(payload.vault, "Vault", 4096)]];
    case "readpaper-add":
      return [["readpaper", "add-paper", cleanText(payload.paperUid, "Paper UID", 300),
        "--repository", cleanText(payload.repository, "ReadPaper", 4096), "--vault", cleanText(payload.vault, "Vault", 4096)]];
    case "readpaper-import":
      return [["readpaper", "import-analysis", cleanText(payload.paperUid, "Paper UID", 300),
        "--provider", webProviderName(payload.provider), "--repository", cleanText(payload.repository, "ReadPaper", 4096),
        "--vault", cleanText(payload.vault, "Vault", 4096)]];
    case "annotation-create": {
      const kind = String(payload.kind || "highlight");
      const motivation = String(payload.motivation || ANNOTATION_MOTIVATIONS[kind] || "");
      if (!ANNOTATION_KINDS.has(kind)) throw new Error(`未知标注类型：${kind}`);
      if (motivation !== ANNOTATION_MOTIVATIONS[kind]) throw new Error("标注类型与 motivation 不匹配。");
      const link = cleanText(payload.pdfLink, "PDF 标注链接", 4000);
      parsePdfAnnotationLink(link);
      const command = [
        "annotation", "create", cleanText(payload.paperUid, "Paper UID", 300), link,
        "--kind", kind, "--motivation", motivation,
        "--body", boundedMultiline(payload.body, "标注正文"),
        "--selected-text", boundedMultiline(payload.selectedText, "所选文本"),
        "--pdf-version", String(Math.max(1, Math.trunc(Number(payload.pdfVersion) || 1))),
        "--apply"
      ];
      return [command];
    }
    case "annotation-index":
      return [[
        "annotation", "ensure-index",
        cleanText(payload.paperUid, "Paper UID", 300),
        "--apply"
      ]];
    case "ai-save": {
      const profile = profileName(payload.profile);
      if (payload.provider === "chatgpt-web") throw new Error(text(
        "网页服务在 Zotero GPT Pro 中设置。请选择其他 Agent 后端以保存此配置。",
        "Configure web services in Zotero GPT Pro. Choose another Agent provider to save this profile."
      ));
      const provider = providerName(payload.provider);
      const model = String(payload.model || "").trim();
      const timeout = Math.min(14400, Math.max(1, Number(payload.timeout) || 1800));
      const reasoningEffort = String(payload.reasoningEffort || "");
      if (!new Set(["", "low", "medium", "high", "xhigh", "max"]).has(reasoningEffort)) {
        throw new Error(`未知推理强度：${reasoningEffort}`);
      }
      const reanalyzeWhen = String(payload.reanalyzeWhen || "identity-changed");
      if (!new Set(["identity-changed", "never", "always"]).has(reanalyzeWhen)) {
        throw new Error(`未知重新分析策略：${reanalyzeWhen}`);
      }
      if (model.length > 200 || /[\u0000-\u001f\u007f]/.test(model)) {
        throw new Error("模型名称包含无效字符或过长。");
      }
      return [[
        "ai",
        "set-profile",
        profile,
        "--provider",
        provider,
        "--model",
        model,
        "--timeout",
        String(timeout),
        "--reasoning-effort",
        reasoningEffort,
        payload.fallback ? "--fallback" : "--no-fallback",
        payload.reuseFeed === false ? "--no-reuse-feed" : "--reuse-feed",
        "--reanalyze-when",
        reanalyzeWhen
      ]];
    }
    case "ai-test":
      return [["ai", "test", "--profile", profileName(payload.profile)]];
    case "ai-providers":
      return [["ai", "providers"]];
    case "ai-profiles":
      return [["ai", "profiles"]];
    case "source-list":
      return [["source", "list"]];
    case "source-status":
      return [["source", "status"]];
    case "source-add":
      return [[
        "source",
        "add",
        githubUrl(payload.url),
        "--name",
        safeName(payload.name, "订阅名称")
      ]];
    case "source-inspect":
      return [["source", "inspect", safeName(payload.name, "订阅名称")]];
    case "source-sync":
      return [["source", "sync", safeName(payload.name, "订阅名称")]];
    case "source-sync-all":
      return [["source", "sync", "--all"]];
    case "source-disable":
      return [["source", "disable", safeName(payload.name, "订阅名称")]];
    case "source-remove":
      return [["source", "remove", safeName(payload.name, "订阅名称")]];
    case "source-trust": {
      const mode = String(payload.mode || "metadata-and-ai");
      if (!new Set(["metadata-only", "metadata-and-ai", "disabled"]).has(mode)) {
        throw new Error(`未知订阅信任模式：${mode}`);
      }
      return [[
        "source", "trust", safeName(payload.name, "订阅名称"), mode
      ]];
    }
    case "templates-list":
      return [["templates", "list"]];
    case "templates-validate":
      return [["templates", "validate"]];
    case "templates-use": {
      const setId = safeName(payload.setId || "academic-zh", "模板集 ID");
      return [["templates", "use", setId]];
    }
    case "user-notes-plan":
      return [["migrate", "user-notes", "--dry-run"]];
    case "user-notes-apply":
      return [["migrate", "user-notes", "--apply"]];
    case "publish-status":
      return [["publish", "status"]];
    case "publish-plan":
      return [["publish", "plan"]];
    case "publish-build":
      return [["publish", "build"]];
    case "publish-configure": {
      const remote = String(payload.remote || "").trim();
      return [[
        "publish",
        "configure",
        "--feed-id",
        safeName(payload.feedId, "Feed ID"),
        "--name",
        cleanText(payload.name, "Feed 名称", 300),
        "--publisher-name",
        cleanText(payload.publisherName, "发布者名称", 300),
        "--publisher-url",
        optionalHttpsUrl(payload.publisherUrl, "发布者 URL"),
        "--data-license",
        cleanText(payload.dataLicense, "数据许可证", 300),
        "--repository-url",
        remote ? githubUrl(remote) : "",
        "--branch",
        branchName(payload.branch || "main")
      ]];
    }
    case "publish-validate":
      return [["publish", "validate"]];
    case "publish-scan":
      return [["publish", "scan"]];
    case "publish-snapshot":
      return [["publish", "snapshot"]];
    case "git-init":
      return [["publish", "git-init", "--remote", githubUrl(payload.remote)]];
    case "git-status":
      return [["publish", "git-status"]];
    case "git-commit":
      return [[
        "publish",
        "commit",
        "--message",
        cleanText(payload.message, "提交说明", 200)
      ]];
    case "git-push":
      return [["publish", "push", "--confirm"]];
    case "publish-auto":
      return [[
        "publish", "auto", "--push", "--confirm-automation"
      ]];
    case "workspace-backup":
      return [["workspace", "backup"]];
    case "workspace-info":
      return [["workspace", "info"]];
    case "workspace-validate":
      return [["workspace", "validate"]];
    case "workspace-repair-preview":
      return [["workspace", "repair", "--dry-run"]];
    case "migrate-status":
      return [["migrate", "status"]];
    case "migrate-plan":
      return [["migrate", "plan"]];
    case "migrate-verify":
      return [["migrate", "verify"]];
    case "paths-validate":
      return [["paths", "validate"]];
    case "paths-preview":
      return [["paths", "preview"]];
    case "render-preview":
      return [["paper", "render-all", "--dry-run"]];
    case "paper-visuals":
      return [["paper", "visuals", "--all"]];
    case "validate-all":
      return [["validate"]];
    case "retry-failed":
      return [["retry-failed"]];
    case "rebuild-index":
      return [["rebuild-index"]];
    case "rebuild-relationships":
      return [["rebuild-relationships"]];
    case "rebuild-bases":
      return [["rebuild-bases"]];
    case "config-validate":
      return [["config", "validate"]];
    case "config-show":
      return [["config", "show", "--resolved"]];
    case "form-flow-status":
      return [["integration", "status", "form-flow"]];
    case "update-check":
      return [["update", "check"]];
    case "update-save":
      return [[
        "update",
        "configure",
        "--repository-url",
        githubUrl(payload.repository),
        payload.autoCheck === false ? "--no-auto-check" : "--auto-check",
        payload.autoStage === false ? "--no-auto-stage" : "--auto-stage"
      ]];
    case "update-stage":
      return [["update", "stage"]];
    case "update-apply":
      return [["update", "apply", "--confirm"]];
    default:
      throw new Error(`不允许的 PaperFlow 操作：${action}`);
  }
}

const DEFAULT_SETTINGS = {
  enabled: true,
  openControlCenterOnStartup: true,
  pdfAnnotationEnabled: true,
  preferPdfPlusSelectionLinks: true,
  inboxIntervalMinutes: 5,
  inboxEventDebounceMs: 1500,
  dailyLocalTime: "08:00",
  catchUpDailyAfterStartup: true,
  sourceSyncEnabled: true,
  sourceSyncIntervalMinutes: 60,
  autoPublishEnabled: false,
  autoPublishIntervalMinutes: 60,
  updateCheckEnabled: true,
  updateCheckIntervalMinutes: 360,
  processTerminationGraceMs: 1500,
  jobTimeoutSeconds: {
    default: 1800,
    inbox: 900,
    daily: 3600,
    "source-sync": 1800,
    "publish-auto": 1800,
    "update-auto": 900,
    migration: 3600,
    "visual-extraction": 3600,
    analysis: 14400
  },
  pythonExecutable: "python",
  preferVaultPython: true,
  pythonRelativePath: "",
  controlCenter: {
    paperValue: "",
    paperPriority: 3,
    paperUseAi: true,
    analyzePaperUid: "",
    analyzeProvider: "configured",
    webProvider: "chatgpt-web",
    readpaperRepository: "",
    aiProfile: "full_analysis",
    aiProvider: "codex",
    aiModel: "",
    aiTimeout: 1800,
    aiReasoningEffort: "high",
    aiFallback: false,
    aiReuseFeed: true,
    aiReanalyzeWhen: "identity-changed",
    sourceName: "community-feed",
    sourceUrl: "",
    publishFeedId: "",
    publishName: "",
    publisherName: "",
    publisherUrl: "",
    dataLicense: "",
    publishBranch: "main",
    publishRemote: "",
    commitMessage: "Update PaperFlow Feed",
    sourceTrust: "metadata-and-ai",
    updateRepository: "https://github.com/threeyang3/PaperRead",
    updateAutoStage: true
  },
  runtime: {
    lastDailyDate: "",
    lastDailyAt: "",
    lastDailyExitCode: null,
    lastInboxAt: "",
    lastInboxExitCode: null,
    lastSourceSyncAt: "",
    lastSourceSyncExitCode: null,
    lastPublishAt: "",
    lastPublishExitCode: null,
    lastUpdateCheckAt: "",
    lastUpdateCheckExitCode: null,
    updateAvailableVersion: "",
    lastMessage: "",
    lastControlAt: "",
    lastControlAction: "",
    lastControlExitCode: null,
    lastControlOutput: "",
    activeJob: null,
    lastAbortReason: "",
    lastAutomationLog: ""
  }
};

function isChinese() {
  const locale =
    globalThis.localStorage?.getItem("language") ||
    globalThis.moment?.locale?.() ||
    "en";
  return String(locale).toLowerCase().startsWith("zh");
}

function text(zh, en) {
  return isChinese() ? zh : en;
}

function propertyLabelCss(labels = PAPER_PROPERTY_LABELS_ZH) {
  const entries = Object.entries(labels);
  const selectors = entries.map(
    ([key]) => `.metadata-property[data-property-key="${key}"] > .metadata-property-key`
  );
  const inputSelectors = selectors.map(
    (selector) => `${selector} > .metadata-property-key-input`
  );
  const focusInputSelectors = inputSelectors.map(
    (selector) => `${selector}:focus`
  );
  const focusLabelSelectors = selectors.map(
    (selector) => `${selector}:has(.metadata-property-key-input:focus)::after`
  );
  const labelRules = entries.map(([key, label]) => (
    `.metadata-property[data-property-key="${key}"] > .metadata-property-key::after` +
    `{content:${JSON.stringify(label)};}`
  ));
  return `
${selectors.join(",\n")} {
  position: relative;
}
${inputSelectors.join(",\n")} {
  color: transparent !important;
  text-shadow: none !important;
}
${selectors.map((selector) => `${selector}::after`).join(",\n")} {
  position: absolute;
  inset-inline-start: 30px;
  inset-inline-end: 6px;
  top: 50%;
  transform: translateY(-50%);
  overflow: hidden;
  color: var(--text-normal);
  font-size: var(--font-ui-small);
  line-height: var(--line-height-tight);
  pointer-events: none;
  text-overflow: ellipsis;
  white-space: nowrap;
}
${focusLabelSelectors.join(",\n")} {
  display: none;
}
${focusInputSelectors.join(",\n")} {
  color: var(--text-normal) !important;
}
${labelRules.join("\n")}
`;
}

function mergedSettings(value) {
  return {
    ...DEFAULT_SETTINGS,
    ...(value || {}),
    runtime: {
      ...DEFAULT_SETTINGS.runtime,
      ...((value || {}).runtime || {})
    },
    jobTimeoutSeconds: {
      ...DEFAULT_SETTINGS.jobTimeoutSeconds,
      ...((value || {}).jobTimeoutSeconds || {})
    },
    controlCenter: {
      ...DEFAULT_SETTINGS.controlCenter,
      ...((value || {}).controlCenter || {}),
      analyzeProvider: value?.controlCenter?.analyzeProvider === "chatgpt-web"
        ? "gpt-pro" : value?.controlCenter?.analyzeProvider || DEFAULT_SETTINGS.controlCenter.analyzeProvider,
      webProvider: value?.controlCenter?.webProvider === "attached-edge"
        ? "chatgpt-web" : value?.controlCenter?.webProvider || DEFAULT_SETTINGS.controlCenter.webProvider
    }
  };
}

function probeSetupRuntime(python) {
  return new Promise((resolve, reject) => {
    const code = "import json,sys; import paperflow.cli; from paperflow._version import __version__; from paperflow.obsidian.onboarding import setup_plan,check_core,prepare_form; print(json.dumps({'version':__version__,'python':sys.executable,'onboarding':True}))";
    const child = spawn(python, ["-c", code], {
      shell: false, windowsHide: true, stdio: ["ignore", "pipe", "pipe"],
      env: { ...process.env, PYTHONUTF8: "1" }
    });
    let stdout = "", stderr = "";
    const timer = setTimeout(() => { child.kill(); reject(new Error(text("环境检测超时", "Runtime check timed out"))); }, 10000);
    child.stdout.on("data", data => { stdout = (stdout + data).slice(-32768); });
    child.stderr.on("data", data => { stderr = (stderr + data).slice(-4096); });
    child.on("error", error => { clearTimeout(timer); reject(error); });
    child.on("close", status => {
      clearTimeout(timer);
      if (status !== 0) return reject(new Error(text("此 Python 环境缺少支持首次向导的 PaperFlow Core，请安装或升级 Core。", "This Python environment needs a PaperFlow Core version with setup support.") + "\n" + stderr));
      try { resolve(JSON.parse(stdout.trim().split(/\r?\n/).pop())); }
      catch { reject(new Error(text("Core 返回了无效的环境信息", "Invalid Core runtime response"))); }
    });
  });
}

class PaperFlowAutomationPlugin extends Plugin {
  async onload() {
    this.settings = mergedSettings(await this.loadData());
    await this.loadRuntimeState();
    await this.loadWorkspaceTimezone();
    this.lastStaticSettings = this.staticSettingsJson();
    const orphanedJob = this.settings.runtime.activeJob;
    this.runningJob = null;
    this.activeChild = null;
    this.activeJob = null;
    this.activeJobStartedAt = "";
    this.activeJobAbortReason = "";
    this.unloading = false;
    if (orphanedJob) {
      this.settings.runtime.lastAbortReason = `orphan-recovered:${orphanedJob.action || "unknown"}`;
      this.settings.runtime.activeJob = null;
    }
    this.inboxEventTimer = null;
    this.controlSaveTimer = null;
    this.started = false;
    this.propertyLabelStyle = null;
    this.installLocalizedPropertyLabels();
    this.statusBar = this.addStatusBarItem();
    this.updateStatus(text("PaperFlow 自动化：等待启动", "PaperFlow automation: waiting"));

    this.registerView(
      CONTROL_VIEW_TYPE,
      (leaf) => new PaperFlowControlCenterView(leaf, this)
    );
    this.addRibbonIcon(
      "library-big",
      text("打开 PaperFlow 控制中心", "Open PaperFlow Control Center"),
      () => void this.activateControlCenter()
    );
    this.addRibbonIcon(
      "highlighter",
      text("从当前 PDF 选区创建 PaperFlow 标注", "Create PaperFlow annotation from current PDF selection"),
      () => void this.openAnnotationModal({ preferSelection: true })
    );
    this.addCommand({
      id: "open-control-center",
      name: text("打开控制中心", "Open Control Center"),
      callback: () => void this.activateControlCenter()
    });
    this.addCommand({
      id: "setup-workspace",
      name: text("首次设置 / 初始化资料库", "First-run setup / Initialize vault"),
      callback: () => this.openSetupWizard()
    });
    this.addCommand({
      id: "import-copied-gpt-pro-result",
      name: text("导入已复制的 GPT Pro 回复", "Import copied GPT Pro reply"),
      callback: () => this.importCopiedWebResult()
    });
    this.addCommand({
      id: "import-gpt-pro-result",
      name: text("导入 GPT Pro 分析文件", "Import GPT Pro analysis file"),
      callback: () => this.pickWebResult()
    });
    this.addCommand({
      id: "open-current-reading",
      name: text("查看当前论文精读", "Open current paper analysis"),
      callback: () => this.openCurrentReading()
    });
    this.addCommand({
      id: "open-paper-reading-workspace",
      name: text("打开论文阅读工作区", "Open paper reading workspace"),
      callback: async () => {
        try {
          await this.openPaperReadingWorkspace();
        } catch (error) {
          new Notice(
            text(
              `无法打开论文阅读工作区：${error.message}`,
              `Could not open the paper reading workspace: ${error.message}`
            ),
            12000
          );
        }
      }
    });
    this.addCommand({
      id: "create-pdf-annotation",
      name: text("从当前 PDF / 选区创建标注", "Create annotation from current PDF / selection"),
      callback: () => void this.openAnnotationModal({ preferSelection: true })
    });
    if (typeof this.app.workspace.on === "function") {
      this.registerEvent(this.app.workspace.on("file-menu", (menu, file) => {
        if (!this.settings.pdfAnnotationEnabled || !["md", "pdf"].includes(file?.extension)) return;
        menu.addItem((item) => item
          .setTitle(text("创建 PaperFlow PDF 标注", "Create PaperFlow PDF annotation"))
          .setIcon("highlighter")
          .onClick(() => void this.openAnnotationModal({
            preferSelection: file.extension === "pdf",
            requestedFile: file
          })));
      }));
    }
    this.addCommand({
      id: "run-inbox-now",
      name: text("立即处理 Inbox", "Process Inbox now"),
      callback: () => this.runJob("inbox", "manual")
    });
    this.addCommand({
      id: "run-daily-now",
      name: text("立即运行每日流程", "Run daily workflow now"),
      callback: () => this.runJob("daily", "manual")
    });
    this.addCommand({
      id: "show-status",
      name: text("显示自动化状态", "Show automation status"),
      callback: () => new Notice(this.statusSummary(), 10000)
    });
    this.addCommand({
      id: "cancel-current-job",
      name: text("取消当前 PaperFlow 任务", "Cancel current PaperFlow job"),
      checkCallback: (checking) => {
        const available = Boolean(this.activeChild);
        if (!checking && available) void this.cancelActiveJob("user");
        return available;
      }
    });
    this.addSettingTab(new PaperFlowAutomationSettingTab(this.app, this));

    this.app.workspace.onLayoutReady(async () => {
      if (!this.hasWorkspace()) {
        this.updateStatus(text("PaperFlow：请完成首次设置", "PaperFlow: first-run setup needed"));
        this.openSetupWizard();
        return;
      }
      const root = this.vaultRoot();
      if (fs.existsSync(path.join(root, ".paperflow", "runtime", "desktop-install.json"))) {
        const python = resolveWorkspacePython(root, this.settings);
        try {
          const result = await this.spawnPaperFlow(python, "", root,
            ["-I", "-m", "paperflow.cli", "zotero", "service", "start", "--auto-port", "--vault", root],
            { action: "core-start" });
          if (result.code !== 0) new Notice(text("论文库的 Core 启动失败，请查看 PaperFlow 日志。", "Core startup failed. See the PaperFlow log."));
        } catch (error) { this.updateStatus(String(error.message || error)); }
      }
      await this.startAutomation();
      if (this.settings.openControlCenterOnStartup) {
        try {
          await this.activateControlCenter();
        } catch (error) {
          new Notice(
            text(
              `PaperFlow 控制中心未能自动打开：${error.message}`,
              `PaperFlow Control Center could not open automatically: ${error.message}`
            ),
            12000
          );
        }
      }
    });
  }

  onunload() {
    this.setupWizard?.close();
    this.handoffNotice?.hide();
    this.handoffNotice = null;
    this.unloading = true;
    this.started = false;
    this.propertyLabelStyle?.remove();
    this.propertyLabelStyle = null;
    if (this.inboxEventTimer !== null) {
      window.clearTimeout(this.inboxEventTimer);
      this.inboxEventTimer = null;
    }
    if (this.controlSaveTimer !== null) {
      window.clearTimeout(this.controlSaveTimer);
      this.controlSaveTimer = null;
      void this.saveSettingsWithNotice();
    }
    if (this.activeChild) {
      void this.cancelActiveJob("unload");
    }
    this.app.workspace.detachLeavesOfType?.(CONTROL_VIEW_TYPE);
    if (!this.activeChild) {
      this.updateStatus(text("PaperFlow 自动化：已停止", "PaperFlow automation: stopped"));
    }
  }

  async openAnnotationModal({ preferSelection = false, requestedFile = null } = {}) {
    if (!this.settings.pdfAnnotationEnabled) {
      new Notice(text("PDF 标注入口已在设置中关闭。", "PDF annotation entry is disabled in settings."));
      return;
    }
    try {
      const context = activePaperContext(this.app, requestedFile);
      let initialLink = nativePdfPageLink(context.pdfPath, 1);
      let adapter = { ok: false, reason: "manual" };
      if (preferSelection && this.settings.preferPdfPlusSelectionLinks) {
        adapter = await copyPdfPlusSelectionLink(this.app, context.pdfPath);
        if (adapter.ok) initialLink = adapter.link;
      }
      new PaperFlowAnnotationModal(this.app, this, context, initialLink, adapter).open();
    } catch (error) {
      new Notice(
        text(`无法创建 PDF 标注：${error.message}`, `Could not create PDF annotation: ${error.message}`),
        12000
      );
    }
  }

  async openCurrentReading() {
    try {
      const context = activePaperContext(this.app);
      const { vault, metadataCache, workspace } = this.app;
      const candidates = vault.getMarkdownFiles().filter(file => {
        const analysis = metadataCache.getFileCache(file)?.frontmatter;
        if (analysis?.type !== "paper-ai-analysis" || analysis.paper_uid !== context.paperUid ||
            typeof analysis.paper_hub !== "string") return false;
        const hub = vault.getAbstractFileByPath(analysis.paper_hub);
        const linked = hub && paperContextFromFrontmatter(metadataCache.getFileCache(hub)?.frontmatter);
        return linked?.paperUid === context.paperUid && linked.pdfPath === context.pdfPath &&
          linked.pdfVersion === context.pdfVersion;
      });
      if (candidates.length !== 1) {
        return new Notice(candidates.length
          ? text("找到多份匹配的精读，请从论文主页打开。", "Multiple matching analyses. Open one from the paper hub.")
          : text("尚未找到精读正文。请在 Zotero 控制中心选择“立即精读”，或导入已复制的回复。",
            "No analysis found. Start reading in the Zotero control center or import a copied reply."));
      }
      // Open the verified file directly. A missing link must never create an empty analysis.
      await workspace.getLeaf("tab").openFile(candidates[0]);
    } catch (error) {
      new Notice(String(error.message || error));
    }
  }

  async openPaperReadingWorkspace() {
    const context = activePaperContext(this.app);
    const result = await this.runControlAction("annotation-index", {
      paperUid: context.paperUid
    });
    if (result.code !== 0) {
      throw new Error(result.stderr || "Unable to refresh the annotation index");
    }
    let payload;
    try {
      payload = JSON.parse(result.stdout);
    } catch {
      throw new Error("PaperFlow returned an invalid annotation index path");
    }
    if (!payload.path) throw new Error("PaperFlow did not return an annotation index path");
    return openReadingWorkspace(this.app, { annotationPath: payload.path });
  }

  installLocalizedPropertyLabels() {
    if (!isChinese() || !globalThis.document?.head) return;
    globalThis.document.getElementById(PROPERTY_LABEL_STYLE_ID)?.remove();
    const style = globalThis.document.createElement("style");
    style.id = PROPERTY_LABEL_STYLE_ID;
    style.textContent = propertyLabelCss();
    globalThis.document.head.appendChild(style);
    this.propertyLabelStyle = style;
  }

  saveSettings() {
    const serialized = this.staticSettingsJson();
    // Save in request order even if a previous write is still waiting on the Vault.
    const write = (this.settingsWrite || Promise.resolve()).then(async () => {
      if (serialized !== this.lastStaticSettings) {
        await this.saveData(JSON.parse(serialized));
        this.lastStaticSettings = serialized;
      }
      await this.saveRuntimeState();
    });
    // Report the failure to this caller, but let the next save retry.
    this.settingsWrite = write.catch(() => {});
    return write;
  }

  async saveSettingsWithNotice() {
    try {
      await this.saveSettings();
    } catch (error) {
      new Notice(text(`PaperFlow：保存失败：${error.message}`, `PaperFlow: save failed: ${error.message}`), 12000);
    }
  }

  runtimeStatePath() {
    return path.resolve(this.vaultRoot(), ".paperflow", "runtime", "plugin-state.json");
  }

  staticSettingsJson() {
    const value = { ...this.settings };
    delete value.runtime;
    return JSON.stringify(value);
  }

  async loadRuntimeState() {
    const target = this.runtimeStatePath();
    try {
      this.settings.runtime = {
        ...DEFAULT_SETTINGS.runtime,
        ...JSON.parse(await fs.promises.readFile(target, "utf8"))
      };
    } catch {
      this.settings.runtime = {
        ...DEFAULT_SETTINGS.runtime,
        ...(this.settings.runtime || {})
      };
    }
  }

  async refreshSchedulerMarkers() {
    // Only the three scheduler tracks are shared with Core. A previous plugin
    // snapshot must not replace live controls, messages or the active child.
    let state;
    try {
      state = JSON.parse(await fs.promises.readFile(this.runtimeStatePath(), "utf8"));
    } catch (error) {
      if (error.code === "ENOENT" || error instanceof SyntaxError) return;
      throw error;
    }
    const runtime = this.settings.runtime;
    for (const track of ["Daily", "Inbox", "SourceSync"]) {
      const when = `last${track}At`;
      const code = `last${track}ExitCode`;
      const disk = Date.parse(state?.[when]);
      const local = Date.parse(runtime[when]);
      if (!Number.isFinite(disk) || (Number.isFinite(local) && local >= disk)) continue;
      runtime[when] = state[when];
      runtime[code] = state[code] ?? null;
      if (track === "Daily") {
        runtime.lastDailyDate = workspaceClock(new Date(disk), this.settings.timezone).date;
      }
    }
  }

  async saveRuntimeState() {
    const target = this.runtimeStatePath();
    await fs.promises.mkdir(path.dirname(target), { recursive: true });
    await this.refreshSchedulerMarkers();
    const temporary = `${target}.${process.pid}.${Date.now()}.${Math.random().toString(16).slice(2)}.tmp`;
    try {
      await fs.promises.writeFile(
        temporary,
        `${JSON.stringify(this.settings.runtime, null, 2)}\n`,
        "utf8"
      );
      await fs.promises.rename(temporary, target);
    } catch (error) {
      try {
        await fs.promises.unlink(temporary);
      } catch {
        // Ignore cleanup failure for a temporary file that was never created.
      }
      throw error;
    }
  }

  scheduleControlSettingsSave() {
    if (this.controlSaveTimer !== null) {
      window.clearTimeout(this.controlSaveTimer);
    }
    this.controlSaveTimer = window.setTimeout(() => {
      this.controlSaveTimer = null;
      void this.saveSettingsWithNotice();
    }, 250);
  }

  async importCopiedWebResult(repository, confirmedReply) {
    let directory;
    try {
      const raw = confirmedReply ?? (await navigator.clipboard.readText()).trim();
      if (Buffer.byteLength(raw, "utf8") > 4 * 1024 * 1024) {
        throw new Error(text("分析回复超过 4 MiB。", "The reply exceeds 4 MiB."));
      }
      if (!raw || !raw.includes("{")) {
        throw new Error(text("请先复制 GPT Pro 返回的完整回复。", "Copy the complete GPT Pro reply first."));
      }
      directory = await fs.promises.mkdtemp(path.join(os.tmpdir(), "paperflow-result-"));
      const resultFile = path.join(directory, "reply.json");
      await fs.promises.writeFile(resultFile, raw, { mode: 0o600 });
      const result = await this.runControlAction("import-web-result", {
        resultFile, repository, checkHandoff: !confirmedReply
      });
      if (result.code === 2 && !confirmedReply) {
        let receipt;
        try { receipt = JSON.parse(result.stdout); } catch { return; }
        if (receipt.status === "handoff-mismatch") {
          this.handoffNotice?.hide();
          const fragment = document.createDocumentFragment();
          const description = document.createElement("p");
          description.textContent = text(
            `已准备 ${receipt.expected_paper} · ${receipt.expected_provider}。回包来自 ${receipt.paper_uid} · ${receipt.provider}。`,
            `Prepared ${receipt.expected_paper} · ${receipt.expected_provider}. Reply identifies ${receipt.paper_uid} · ${receipt.provider}.`
          );
          const confirm = document.createElement("button");
          confirm.textContent = text("按回包信息导入", "Import as identified");
          const cancel = document.createElement("button");
          cancel.textContent = text("取消", "Cancel");
          fragment.append(description, confirm, cancel);
          const notice = new Notice(fragment, 0);
          this.handoffNotice = notice;
          const dismiss = () => {
            notice.hide();
            if (this.handoffNotice === notice) this.handoffNotice = null;
          };
          cancel.addEventListener("click", dismiss);
          confirm.addEventListener("click", () => {
            if (this.handoffNotice !== notice) return;
            dismiss();
            return this.importCopiedWebResult(repository, raw);
          });
        }
      }
    } catch (error) {
      new Notice(String(error.message || error));
    } finally {
      if (directory) await fs.promises.rm(directory, { recursive: true, force: true });
    }
  }

  async copyWebPrompt(provider) {
    try {
      const { paperUid } = activePaperContext(this.app);
      const result = await this.runControlAction("web-prepare", { paperUid, provider, allowPdfUpload: true });
      if (result.code !== 0) return;
      const { prompt_path } = JSON.parse(result.stdout);
      const prompt = await fs.promises.readFile(prompt_path, "utf8");
      await navigator.clipboard.writeText(prompt);
      const site = WEB_ANALYSIS_PROVIDERS.find(([name]) => name === provider)[1];
      new Notice(text(`已复制 ${paperUid} 的提示词。在 Edge 的 ${site} 标签页确认 GPT Connector 已连接，再粘贴到 Zotero GPT Pro。`,
        `Prompt copied for ${paperUid}. Check GPT Connector in the ${site} Edge tab, then paste in Zotero GPT Pro.`));
    } catch (error) {
      new Notice(String(error.message || error));
    }
  }

  pickWebResult() {
    const picker = document.createElement("input");
    picker.type = "file";
    picker.accept = ".json,application/json";
    picker.addEventListener("change", async () => {
      const file = picker.files?.[0];
      if (!file) return;
      try {
        const resultFile = file.path || require("electron").webUtils.getPathForFile(file);
        await this.runControlAction("import-web-result", { resultFile });
      } catch (error) {
        new Notice(String(error.message || error));
      }
    }, { once: true });
    picker.click();
  }

  async activateControlCenter() {
    const workspace = this.app.workspace;
    let leaf = workspace.getLeavesOfType(CONTROL_VIEW_TYPE)[0];
    if (!leaf) {
      leaf = workspace.getRightLeaf(false);
      if (!leaf) throw new Error("无法创建 PaperFlow 控制中心视图。");
      await leaf.setViewState({
        type: CONTROL_VIEW_TYPE,
        active: true
      });
    }
    workspace.revealLeaf(leaf);
  }

  refreshControlCenter() {
    for (const leaf of this.app.workspace.getLeavesOfType?.(CONTROL_VIEW_TYPE) || []) {
      leaf.view?.updateRuntime?.();
    }
  }

  vaultRoot() {
    const adapter = this.app.vault.adapter;
    if (!Platform.isDesktopApp || typeof adapter.getBasePath !== "function") {
      throw new Error(text("PaperFlow 自动化仅支持 Obsidian 桌面版。", "PaperFlow automation requires Obsidian Desktop."));
    }
    return path.resolve(adapter.getBasePath());
  }

  updateStatus(message) {
    this.settings.runtime.lastMessage = message;
    if (this.statusBar) {
      this.statusBar.setText(message);
      this.statusBar.setAttr("aria-label", message);
    }
  }

  statusSummary() {
    const runtime = this.settings.runtime;
    return [
      text("PaperFlow 自动化", "PaperFlow automation"),
      `${text("状态", "Status")}: ${this.settings.enabled ? text("已启用", "enabled") : text("已停用", "disabled")}`,
      `${text("当前作业", "Running")}: ${this.runningJob || text("无", "none")}`,
      `${text("每日时间", "Daily time")}: ${this.settings.dailyLocalTime} ${this.settings.timezone}`,
      `${text("调度配置", "Scheduler config")}: ${this.schedulerConfigurationError || "OK"}`,
      `${text("Inbox 间隔", "Inbox interval")}: ${this.settings.inboxIntervalMinutes} min`,
      `${text("最近每日运行", "Last daily")}: ${runtime.lastDailyAt || "-"}`,
      `${text("最近 Inbox 运行", "Last Inbox")}: ${runtime.lastInboxAt || "-"}`,
      `${text("最近订阅同步", "Last source sync")}: ${runtime.lastSourceSyncAt || "-"}`,
      `${text("最近自动发布", "Last auto publish")}: ${runtime.lastPublishAt || "-"}`,
      `${text("最近更新检查", "Last update check")}: ${runtime.lastUpdateCheckAt || "-"}`,
      `${text("最近消息", "Last message")}: ${runtime.lastMessage || "-"}`
    ].join("\n");
  }

  async startAutomation() {
    if (!this.hasWorkspace()) {
      this.updateStatus(text("PaperFlow：请完成首次设置", "PaperFlow: first-run setup needed"));
      return;
    }
    if (this.started) return;
    this.started = true;
    if (!Platform.isDesktopApp) {
      this.updateStatus(text("PaperFlow 自动化：桌面版限定", "PaperFlow automation: desktop only"));
      return;
    }
    if (!this.settings.enabled) {
      this.updateStatus(text("PaperFlow 自动化：已停用", "PaperFlow automation: disabled"));
      return;
    }
    if (this.schedulerConfigurationError) {
      const message = text(
        `PaperFlow 自动化：时区配置错误：${this.schedulerConfigurationError}`,
        `PaperFlow automation: timezone configuration error: ${this.schedulerConfigurationError}`
      );
      this.updateStatus(message);
      new Notice(message, 12000);
      return;
    }
    await this.writeLocaleMarker();

    try {
      parseLocalTime(this.settings.dailyLocalTime);
    } catch (error) {
      const message = text(
        `PaperFlow 自动化：配置错误：${error.message}`,
        `PaperFlow automation: configuration error: ${error.message}`
      );
      this.updateStatus(message);
      new Notice(message, 12000);
      return;
    }
    const intervalMinutes = Math.max(1, Number(this.settings.inboxIntervalMinutes) || 5);
    this.registerEvent(
      this.app.vault.on("create", (file) => this.onVaultFileEvent(file))
    );
    this.registerEvent(
      this.app.vault.on("modify", (file) => this.onVaultFileEvent(file))
    );
    this.registerEvent(
      this.app.vault.on("rename", (file) => this.onVaultFileEvent(file))
    );
    this.registerInterval(
      window.setInterval(() => void this.runJob("inbox", "interval"), intervalMinutes * 60 * 1000)
    );
    this.registerInterval(
      window.setInterval(() => void this.checkAutomationTracks(), 60 * 1000)
    );

    await this.checkAutomationTracks();
    const startupTimer = window.setTimeout(() => void this.runJob("inbox", "startup"), 5000);
    this.register(() => window.clearTimeout(startupTimer));
    this.updateStatus(text("PaperFlow 自动化：已启用", "PaperFlow automation: enabled"));
    await this.saveSettings();
  }

  onVaultFileEvent(file) {
    if (!isInboxRequestPath(file?.path)) {
      return;
    }
    if (this.inboxEventTimer !== null) {
      window.clearTimeout(this.inboxEventTimer);
    }
    const delay = Math.max(250, Number(this.settings.inboxEventDebounceMs) || 1500);
    this.inboxEventTimer = window.setTimeout(() => {
      this.inboxEventTimer = null;
      void this.runJob("inbox", "vault-event");
    }, delay);
  }

  async writeLocaleMarker() {
    const root = this.vaultRoot();
    const state = path.resolve(root, ".paperflow", "state");
    const marker = path.resolve(state, "obsidian-locale.json");
    const relative = path.relative(root, marker);
    if (relative.startsWith("..") || path.isAbsolute(relative)) {
      throw new Error("Obsidian locale marker escaped the Vault");
    }
    await fs.promises.mkdir(state, { recursive: true });
    await fs.promises.writeFile(
      marker,
      JSON.stringify({
        locale: isChinese() ? "zh-CN" : "en",
        source: "obsidian",
        updated_at: new Date().toISOString()
      }, null, 2) + "\n",
      "utf8"
    );
  }

  async checkDaily() {
    if (!this.settings.enabled || this.runningJob) return false;
    const result = shouldRunDaily(this.settings);
    if (result.due) {
      await this.runJob("daily", "catch-up");
      return true;
    }
    return false;
  }

  async coreOwnsAutomation() {
    try {
      await this.refreshSchedulerMarkers();
    } catch (_error) {}
    try {
      const port = await this.coreSessionPort();
      const health = await this.coreRequest("/health", undefined, port);
      if (health.service !== "paperflow-core" || health.status !== "ready" ||
          health.scheduler?.owner !== "core" || health.scheduler.error) return false;
      // Another vault's Core can occupy the same port after an unclean shutdown.
      const authenticated = await this.coreRequest("/jobs?limit=1", undefined, port);
      return Array.isArray(authenticated.jobs);
    } catch (_error) { return false; }
  }

  async subscriptionConfiguredForCore() {
    const ownerOverride = process.env.PAPERFLOW__OBSIDIAN__SCHEDULER_OWNER;
    if (ownerOverride !== undefined) {
      try {
        return JSON.parse(ownerOverride) === "core";
      } catch {
        return ownerOverride === "core";
      }
    }
    const workspace = path.join(this.vaultRoot(), ".paperflow");
    for (const name of ["workspace.local.yaml", "workspace.yaml"]) {
      try {
        const settings = parseYaml(await fs.promises.readFile(path.join(workspace, name), "utf8"));
        const owner = settings?.obsidian?.scheduler_owner;
        if (owner === "core" || owner === "obsidian") return owner === "core";
      } catch (error) {
        if (error.code !== "ENOENT") return false;
      }
    }
    return false;
  }

  async sourceSyncFallback() {
    const enabled = this.settings.sourceSyncEnabled;
    const minutes = this.settings.sourceSyncIntervalMinutes;
    if (await this.subscriptionConfiguredForCore()) {
      try {
        const file = path.join(this.vaultRoot(), ".paperflow", "state", "subscription-schedule.json");
        const saved = JSON.parse(await fs.promises.readFile(file, "utf8"));
        const interval = saved.interval_minutes;
        return {
          enabled: typeof saved.enabled === "boolean" ? saved.enabled : enabled,
          minutes: Number.isInteger(interval) && interval >= 1 && interval <= 1440 ? interval : minutes
        };
      } catch {
        // A Vault without a Core override keeps its Obsidian fallback settings.
      }
    }
    return { enabled, minutes };
  }

  async coreSessionPort() {
    const workspace = path.join(this.vaultRoot(), ".paperflow");
    const session = JSON.parse(await fs.promises.readFile(path.join(workspace, "state", "zotero-core-session.json"), "utf8"));
    const address = /^http:\/\/127\.0\.0\.1:([1-9][0-9]{0,4})\/?$/.exec(session.base_url);
    const port = Number(address?.[1]);
    if (!port || port > 65535) throw new Error("Invalid PaperFlow Core loopback address");
    return port;
  }

  async coreRequest(endpoint, data, port) {
    port ??= await this.coreSessionPort();
    const body = data === undefined ? null : JSON.stringify(data);
    const headers = {};
    if (endpoint !== "/health") {
      const tokenFile = path.join(this.vaultRoot(), ".paperflow/runtime/zotero-core-session.token");
      const token = (await fs.promises.readFile(tokenFile, "utf8")).trim();
      if (!token) throw new Error("Missing PaperFlow Core session token");
      headers.Authorization = `Bearer ${token}`;
    }
    if (body !== null) {
      headers["Content-Type"] = "application/json";
      headers["Content-Length"] = Buffer.byteLength(body);
    }
    return new Promise((resolve, reject) => {
      const request = http.request({
        hostname: "127.0.0.1",
        port,
        path: endpoint,
        method: body === null ? "GET" : "POST",
        headers,
        agent: false,
        signal: AbortSignal.timeout(3000)
      }, (response) => {
        if (response.statusCode < 200 || response.statusCode >= 300) {
          response.resume();
          reject(new Error("PaperFlow Core request failed"));
          return;
        }
        let value = "";
        response.setEncoding("utf8");
        response.on("data", (chunk) => {
          value += chunk;
          if (value.length > 65536) request.destroy(new Error("PaperFlow Core response was too large"));
        });
        response.on("error", reject);
        response.on("end", () => {
          try {
            const result = JSON.parse(value);
            if (!result.ok) throw new Error("PaperFlow Core request failed");
            resolve(result);
          } catch (error) {
            reject(error);
          }
        });
      });
      request.on("error", reject);
      request.end(body);
    });
  }

  async checkAutomationTracks() {
    const coreOwner = await this.coreOwnsAutomation();
    if (!this.settings.enabled || this.runningJob) return;
    if (!coreOwner && await this.checkDaily()) return;
    const runtime = this.settings.runtime;
    if (!coreOwner) {
      const source = await this.sourceSyncFallback();
      if (source.enabled && intervalDue(runtime.lastSourceSyncAt, source.minutes)) {
        await this.runJob("source-sync", "schedule");
        return;
      }
    }
    if (
      this.settings.autoPublishEnabled &&
      intervalDue(
        runtime.lastPublishAt,
        this.settings.autoPublishIntervalMinutes
      )
    ) {
      await this.runJob("publish-auto", "schedule");
      return;
    }
    if (
      this.settings.updateCheckEnabled &&
      intervalDue(
        runtime.lastUpdateCheckAt,
        this.settings.updateCheckIntervalMinutes
      )
    ) {
      await this.runJob("update-auto", "schedule");
    }
  }

  async runJob(kind, trigger) {
    if (["daily", "inbox", "source-sync"].includes(kind) && trigger !== "manual") {
      if (await this.coreOwnsAutomation()) return;
      if (kind === "source-sync" && !(await this.sourceSyncFallback()).enabled) return;
    }
    if (!this.settings.enabled) {
      if (trigger === "manual") new Notice(text("PaperFlow 自动化当前已停用。", "PaperFlow automation is disabled."));
      return;
    }
    if (this.runningJob) {
      this.updateStatus(text(`PaperFlow：${this.runningJob} 运行中，跳过 ${kind}`, `PaperFlow: ${this.runningJob} running; skipped ${kind}`));
      return;
    }

    const root = this.vaultRoot();
    const python = resolveWorkspacePython(root, this.settings);
    const source = "";

    this.runningJob = kind;
    this.updateStatus(text(`PaperFlow：正在运行 ${kind}`, `PaperFlow: running ${kind}`));
    const started = Date.now();

    try {
      await this.saveSettings();
      if (this.unloading) return;
      const result = await this.spawnPaperFlow(python, source, root, jobArguments(kind));
      if (this.unloading) return;
      const now = new Date();
      const clock = workspaceClock(now, this.settings.timezone);
      const timestamp = now.toISOString();
      if (kind === "daily") {
        this.settings.runtime.lastDailyDate = clock.date;
        this.settings.runtime.lastDailyAt = timestamp;
        this.settings.runtime.lastDailyExitCode = result.code;
      } else if (kind === "inbox") {
        this.settings.runtime.lastInboxAt = timestamp;
        this.settings.runtime.lastInboxExitCode = result.code;
      } else if (kind === "source-sync") {
        this.settings.runtime.lastSourceSyncAt = timestamp;
        this.settings.runtime.lastSourceSyncExitCode = result.code;
      } else if (kind === "publish-auto") {
        this.settings.runtime.lastPublishAt = timestamp;
        this.settings.runtime.lastPublishExitCode = result.code;
      } else if (kind === "update-auto") {
        this.settings.runtime.lastUpdateCheckAt = timestamp;
        this.settings.runtime.lastUpdateCheckExitCode = result.code;
        if (result.code === 0) {
          try {
            const update = JSON.parse(result.stdout);
            if (update.update_available) {
              this.settings.runtime.updateAvailableVersion =
                String(update.latest_version || "");
              new Notice(
                text(
                  `PaperFlow ${update.latest_version} 已发现并安全暂存；请在控制中心确认升级。`,
                  `PaperFlow ${update.latest_version} was found and safely staged; confirm the upgrade in Control Center.`
                ),
                15000
              );
            }
          } catch {
            // Keep the raw output available without trusting non-JSON text.
          }
        }
      }
      const elapsed = ((Date.now() - started) / 1000).toFixed(1);
      const message = result.code === 0
        ? text(`PaperFlow：${kind} 完成（${elapsed}s）`, `PaperFlow: ${kind} completed (${elapsed}s)`)
        : text(`PaperFlow：${kind} 失败，退出码 ${result.code}`, `PaperFlow: ${kind} failed with exit code ${result.code}`);
      this.updateStatus(message);
      if (
        result.code !== 0 ||
        trigger === "manual" ||
        (trigger === "schedule" && kind === "publish-auto" && result.code !== 0)
      ) {
        const detail = (result.stderr || result.stdout || "").trim().slice(-1000);
        new Notice(detail ? `${message}\n${detail}` : message, 12000);
      }
    } catch (error) {
      const message = text(`PaperFlow：${kind} 启动失败：${error.message}`, `PaperFlow: failed to start ${kind}: ${error.message}`);
      this.updateStatus(message);
      if (trigger === "manual") new Notice(message, 12000);
    } finally {
      this.runningJob = null;
      if (!this.unloading) await this.saveSettingsWithNotice();
    }
  }

  hasWorkspace() {
    return fs.existsSync(path.join(this.vaultRoot(), ".paperflow", "workspace.yaml"));
  }

  openSetupWizard() {
    if (!this.setupWizard) {
      this.setupWizard = new PaperFlowSetupModal(this.app, this);
      this.setupWizard.open();
    }
    return this.setupWizard;
  }

  async runControlAction(action, payload = {}, options = {}) {
    let commands;
    try {
      commands = controlCommands(action, payload);
    } catch (error) {
      const message = text(
        `PaperFlow：${error.message}`,
        `PaperFlow: ${error.message}`
      );
      new Notice(message, 10000);
      throw error;
    }
    if (this.runningJob) {
      const message = text(
        `PaperFlow：${this.runningJob} 运行中，请稍后再试。`,
        `PaperFlow: ${this.runningJob} is running; try again later.`
      );
      new Notice(message, 8000);
      return { code: 75, stdout: "", stderr: message };
    }
    const root = this.vaultRoot();
    const python = options.pythonOverride || resolveWorkspacePython(root, this.settings);
    const source = "";
    const started = Date.now();
    const output = [];
    let result = { code: 0, stdout: "", stderr: "" };

    this.runningJob = action;
    this.updateStatus(text(`PaperFlow：正在执行 ${action}`, `PaperFlow: running ${action}`));
    this.refreshControlCenter();
    try {
      for (const argumentsList of commands) {
        output.push(`$ paperflow ${redactCommandArguments(argumentsList).join(" ")}`);
        result = await this.spawnPaperFlow(
          python,
          source,
          root,
          ["-m", "paperflow.cli", ...argumentsList]
        );
        if (this.unloading) return result;
        // The plugin and Vault CLI can be upgraded separately. Only retry
        // when the older CLI rejected the flag before invoking the command.
        if (argumentsList[0] === "readpaper" && argumentsList.at(-1) === "--summary" &&
            result.code === 2 && /(?:No such option:|unrecognized arguments:)\s+--summary\b/i.test(result.stderr || "")) {
          result = await this.spawnPaperFlow(
            python, source, root, ["-m", "paperflow.cli", ...argumentsList.slice(0, -1)]
          );
          if (this.unloading) return result;
        }
        const detail = (result.stdout || result.stderr || "").trim();
        if (detail) output.push(detail);
        if (result.code !== 0) break;
      }
      const elapsed = ((Date.now() - started) / 1000).toFixed(1);
      this.settings.runtime.lastControlAt = new Date().toISOString();
      this.settings.runtime.lastControlAction = action;
      this.settings.runtime.lastControlExitCode = result.code;
      this.settings.runtime.lastControlOutput = output.join("\n\n").slice(-16000);
      let message = result.code === 0
        ? text(`PaperFlow：${action} 完成（${elapsed}s）`, `PaperFlow: ${action} completed (${elapsed}s)`)
        : text(`PaperFlow：${action} 失败，退出码 ${result.code}`, `PaperFlow: ${action} failed with exit code ${result.code}`);
      let receipt;
      if (action === "import-web-result" || action === "readpaper-retry") {
        try { receipt = JSON.parse(result.stdout); } catch { /* CLI diagnostics are in the output panel. */ }
        if (receipt?.status === "writeback-pending") {
          message = text(`回复已保存到 Vault。ReadPaper 写回失败：${receipt.readpaper_error}。处理后点击「重试待写回」。`,
            `Saved in the vault. ReadPaper export failed: ${receipt.readpaper_error}. Resolve the issue and retry pending exports.`);
        } else if (receipt?.status === "handoff-mismatch") {
          message = text("回包的论文或服务与提示词不同，请核对。", "The reply identifies a different paper or website.");
        } else if (Array.isArray(receipt?.pending)) {
          const first = receipt.pending[0];
          const detail = first ? [first.paper_uid || first.id, first.provider, first.error].filter(Boolean).join(" · ") : "";
          const pending = receipt.pending_count ?? receipt.pending.length;
          message = text(`已补写 ${receipt.completed} 条，待写回 ${pending} 条。`, `Exported ${receipt.completed}, pending ${pending}. `) + detail;
        } else if (receipt?.paper_uid) {
          message = text(`已保存 ${receipt.paper_uid} 的回复${receipt.readpaper ? "，并已更新 ReadPaper" : ""}。`,
            `Saved the reply for ${receipt.paper_uid}${receipt.readpaper ? " and updated ReadPaper" : ""}.`);
        }
      }
      if (action === "readpaper-health" && result.code === 0) {
        const h = JSON.parse(result.stdout);
        const failed = (h.publication.retryable || 0) + (h.publication.review || 0) + (h.publication.invalid || 0);
        message = text(
          `Core ${h.core} · 目录已处理 ${h.processed} · 本机归档 ${h.archived} · 问题 ${h.issues} · 同步错误 ${h.sync_errors} · 待复核发布 ${failed}`,
          `Core ${h.core} · Processed ${h.processed} · Archived ${h.archived} · Issues ${h.issues} · Sync errors ${h.sync_errors} · Review ${failed}`);
        if (h.first_issue) message += " · " + h.first_issue.paper_uid + " · " + h.first_issue.issues.join(", ");
      }
      if (action === "readpaper-recheck" && result.code === 0) {
        message = text("已核实文件并恢复本篇同步。", "Paper verified and sync resumed.");
      }
      if (action.startsWith("readpaper-auto-") && result.code === 0) {
        const state = JSON.parse(result.stdout);
        const count = state.paper_count ?? Object.keys(state.papers || {}).length;
        const checked = state.checked_at && new Date(state.checked_at).toLocaleString("zh-CN", { timeZone: "Asia/Shanghai", hour12: false });
        const problem = state.first_error || Object.values(state.errors || {})[0] || (state.git?.startsWith("local-cache:") ? state.git : "");
        const issueCount = state.error_count || 1;
        message = !state.enabled ? text("ReadPaper 自动同步已暂停。", "ReadPaper auto-sync paused.")
          : problem ? text(`已同步 ${count} 篇，发现 ${issueCount} 个问题。首个问题为 ${problem}`, `Synced ${count} papers. ${issueCount} issue(s). First issue: ${problem}`)
          : !state.checked_at ? text("自动同步已开启，等待此 Vault 的 Core 运行。", "Auto-sync enabled, waiting for this vault’s Core.")
          : text(`上次检查 ${checked}，已同步 ${count} 篇归档论文。`, `Checked ${checked} (Beijing), synced ${count} archived papers.`);
        if (state.enabled && state.git === "local-changes") message += text(" 仓库有本地改动，本轮使用本地内容。", " Local changes present, using the local checkout.");
      }
      this.updateStatus(message);
      if (!(payload.checkHandoff && receipt?.status === "handoff-mismatch")) {
        new Notice(message, result.code === 0 ? 5000 : 12000);
      }
      return result;
    } catch (error) {
      const message = text(
        `PaperFlow：${action} 启动失败：${error.message}`,
        `PaperFlow: ${action} failed to start: ${error.message}`
      );
      this.settings.runtime.lastControlAt = new Date().toISOString();
      this.settings.runtime.lastControlAction = action;
      this.settings.runtime.lastControlExitCode = -1;
      this.settings.runtime.lastControlOutput = message;
      this.updateStatus(message);
      new Notice(message, 12000);
      return { code: -1, stdout: "", stderr: message };
    } finally {
      this.runningJob = null;
      if (!this.unloading) {
        await this.saveSettingsWithNotice();
        this.refreshControlCenter();
      }
    }
  }

  timeoutForJob(kind = "") {
    const configured = this.settings.jobTimeoutSeconds || {};
    const key = String(kind || "default");
    const value = Number(configured[key] ?? configured.default ?? 1800);
    return Math.min(24 * 60 * 60, Math.max(1, value));
  }

  async loadWorkspaceTimezone() {
    const target = path.resolve(
      this.vaultRoot(),
      ".paperflow",
      "workspace.yaml"
    );
    try {
      this.settings.timezone = workspaceTimezoneFromYaml(
        await fs.promises.readFile(target, "utf8")
      );
      this.schedulerConfigurationError = "";
    } catch (error) {
      this.schedulerConfigurationError = String(error?.message || error);
    }
  }

  async cancelActiveJob(reason = "user") {
    const child = this.activeChild;
    if (!child) return false;
    this.activeJobAbortReason = String(reason || "user");
    this.settings.runtime.lastAbortReason = this.activeJobAbortReason;
    await terminateProcessTree(child, {
      gracefulMs: this.settings.processTerminationGraceMs,
      force: true
    });
    return true;
  }

  spawnPaperFlow(python, source, root, args, options = {}) {
    return new Promise((resolve, reject) => {
      if (
        this.activeChild &&
        this.activeChild.exitCode === null &&
        this.activeChild.signalCode === null
      ) {
        reject(new Error("A PaperFlow child process is already running"));
        return;
      }
      const action = String(options.action || this.runningJob || "paperflow");
      const timeoutSeconds = Number(
        options.timeoutSeconds ?? this.timeoutForJob(action)
      );
      const logDirectory = path.resolve(root, ".paperflow", "logs", "automation");
      fs.mkdirSync(logDirectory, { recursive: true });
      const stamp = new Date().toISOString().replace(/[:.]/g, "-");
      const safeAction = action.replace(/[^A-Za-z0-9._-]+/g, "_");
      const logPath = path.resolve(logDirectory, `${stamp}-${safeAction}.log`);
      const log = fs.createWriteStream(logPath, {
        encoding: "utf8",
        flags: "a"
      });
      const logClosed = new Promise(done => {
        log.once("error", done);
        log.once("close", () => done());
      });
      let child;
      try {
        child = spawn(python, args, {
        cwd: root,
        shell: false,
        windowsHide: true,
        detached: process.platform !== "win32",
        stdio: ["ignore", "pipe", "pipe"],
        env: {
          ...process.env,
          PAPERFLOW_VAULT: root,
          PAPERFLOW_WEB_ANALYSIS_PRODUCER: "gpt-pro",
          PYTHONUTF8: "1"
        }
      });
      } catch (error) {
        log.end();
        reject(error);
        return;
      }
      this.activeChild = child;
      this.activeJob = action;
      this.activeJobStartedAt = new Date().toISOString();
      this.activeJobAbortReason = "";
      this.settings.runtime.activeJob = {
        action,
        pid: Number(child.pid),
        started_at: this.activeJobStartedAt,
        log: path.relative(root, logPath).replaceAll("\\", "/")
      };
      this.settings.runtime.lastAutomationLog =
        path.relative(root, logPath).replaceAll("\\", "/");
      let stdout = "";
      let stderr = "";
      const stdoutRedactor = createAutomationLogRedactor();
      const stderrRedactor = createAutomationLogRedactor();
      let logBytes = 0;
      const append = (current, chunk) => (current + chunk.toString("utf8")).slice(-16000);
      const writeLog = (streamName, text) => {
        if (!text) return;
        if (logBytes >= AUTOMATION_LOG_MAX_BYTES) return;
        const entry = Buffer.from(`[${streamName}] ${text}`, "utf8");
        const remaining = AUTOMATION_LOG_MAX_BYTES - logBytes;
        const bounded = entry.subarray(0, remaining);
        log.write(bounded);
        logBytes += bounded.length;
      };
      child.stdout.on("data", (chunk) => {
        const text = stdoutRedactor.push(chunk);
        stdout = append(stdout, text);
        writeLog("stdout", text);
      });
      child.stderr.on("data", (chunk) => {
        const text = stderrRedactor.push(chunk);
        stderr = append(stderr, text);
        writeLog("stderr", text);
      });
      let settled = false;
      const timeout = setTimeout(() => {
        if (settled || this.activeChild !== child) return;
        this.activeJobAbortReason = "timeout";
        this.settings.runtime.lastAbortReason = "timeout";
        void terminateProcessTree(child, {
          gracefulMs: options.gracefulMs ?? this.settings.processTerminationGraceMs,
          force: true
        });
      }, Math.max(1, timeoutSeconds * 1000));
      const finish = async (error, code, signal) => {
        if (settled) return;
        settled = true;
        clearTimeout(timeout);
        const stdoutTail = stdoutRedactor.flush();
        const stderrTail = stderrRedactor.flush();
        stdout = append(stdout, stdoutTail);
        stderr = append(stderr, stderrTail);
        writeLog("stdout", stdoutTail);
        writeLog("stderr", stderrTail);
        const abortReason = this.activeJobAbortReason;
        log.end();
        const logError = await logClosed;
        if (this.activeChild === child) {
          this.activeChild = null;
          this.activeJob = null;
          this.settings.runtime.activeJob = null;
        }
        if (error || logError) {
          reject(error || logError);
          return;
        }
        const exitCode = abortReason === "timeout"
          ? 124
          : abortReason
            ? 130
            : Number(code ?? -1);
        resolve({
          code: exitCode,
          stdout,
          stderr,
          signal: signal || "",
          timedOut: abortReason === "timeout",
          cancelled: Boolean(abortReason) && abortReason !== "timeout",
          abortReason,
          logPath
        });
      };
      child.once("error", error => finish(error));
      child.once("close", (code, signal) => finish(null, code, signal));
    });
  }
}

class PaperFlowAnnotationModal extends Modal {
  constructor(app, plugin, context, initialLink, adapter) {
    super(app);
    this.plugin = plugin;
    this.context = context;
    this.initialLink = initialLink;
    this.adapter = adapter;
  }

  field(parent, labelText, tag = "input") {
    const label = parent.createEl("label", { cls: "paperflow-annotation-field" });
    label.createEl("span", { text: labelText });
    return label.createEl(tag);
  }

  onOpen() {
    const { contentEl } = this;
    contentEl.addClass("paperflow-annotation-modal");
    contentEl.createEl("div", {
      cls: "paperflow-eyebrow",
      text: text("私有标注 / 中央写入", "PRIVATE ANNOTATION / CENTRAL WRITER")
    });
    contentEl.createEl("h2", {
      text: text("创建 PDF 标注", "Create PDF annotation")
    });
    contentEl.createEl("p", {
      text: this.adapter.ok
        ? text("已从 PDF++ 读取并校验当前选区链接。", "The current PDF++ selection link was captured and verified.")
        : text(
            "未能可靠读取 PDF 选区。请粘贴 PDF++ 复制的选区链接，或填写页码；PaperFlow 不会伪造选区。",
            "The PDF selection could not be read reliably. Paste a PDF++ selection link or enter a page; PaperFlow will not fabricate a selection."
          )
    });
    contentEl.createEl("small", {
      text: `${this.context.paperUid} · ${this.context.pdfPath} · v${this.context.pdfVersion}`
    });

    const parsed = parsePdfAnnotationLink(this.initialLink);
    const page = this.field(contentEl, text("页码", "Page"));
    page.type = "number";
    page.min = "1";
    page.value = String(parsed.page);
    const link = this.field(contentEl, text("PDF / PDF++ 链接", "PDF / PDF++ link"));
    link.value = this.initialLink;
    page.addEventListener("change", () => {
      try {
        const current = parsePdfAnnotationLink(link.value);
        if (!current.selection) link.value = nativePdfPageLink(this.context.pdfPath, page.value);
      } catch {
        link.value = nativePdfPageLink(this.context.pdfPath, page.value);
      }
    });

    const kind = this.field(contentEl, text("类型", "Type"), "select");
    for (const [value, zh, en] of [
      ["highlight", "高亮", "Highlight"],
      ["passage-comment", "评论", "Comment"],
      ["question", "问题", "Question"],
      ["critique", "批评", "Critique"]
    ]) {
      const option = kind.createEl("option", { text: text(zh, en) });
      option.value = value;
    }
    kind.value = "highlight";
    const selectedText = this.field(contentEl, text("所选文本（可选）", "Selected text (optional)"), "textarea");
    selectedText.placeholder = text("粘贴实际看到的文字；不会写进 selection= 坐标", "Paste the text you actually see; it is not used as selection= coordinates");
    const body = this.field(contentEl, text("评论 / 问题（可选）", "Comment / question (optional)"), "textarea");

    const actions = contentEl.createDiv({ cls: "paperflow-modal-actions" });
    const cancel = actions.createEl("button", { text: text("取消", "Cancel") });
    cancel.addEventListener("click", () => this.close());
    const save = actions.createEl("button", {
      cls: "mod-cta",
      text: text("保存并刷新标注索引", "Save and refresh annotation index")
    });
    save.addEventListener("click", async () => {
      try {
        const payload = annotationPayload(this.context, {
          pdfLink: link.value,
          page: page.value,
          kind: kind.value,
          selectedText: selectedText.value,
          body: body.value
        });
        const result = await this.plugin.runControlAction("annotation-create", payload);
        if (result.code === 0) this.close();
      } catch (error) {
        new Notice(text(`标注未保存：${error.message}`, `Annotation was not saved: ${error.message}`), 12000);
      }
    });
  }

  onClose() {
    this.contentEl.empty();
  }
}

class PaperFlowSetupModal extends Modal {
  constructor(app, plugin) {
    super(app);
    this.plugin = plugin;
    this.stage = "environment";
    this.probe = probeSetupRuntime;
    this.python = resolveWorkspacePython(plugin.vaultRoot(), plugin.settings);
    this.busy = false;
    this.closed = false;
    this.message = "";
  }

  onOpen() { this.render(); }
  onClose() { this.closed = true; this.plugin.setupWizard = null; this.contentEl.empty(); }

  button(parent, label, action, primary = false) {
    const button = parent.createEl("button", { text: label, cls: primary ? "mod-cta" : "" });
    button.disabled = this.busy;
    button.addEventListener("click", () => void this.perform(action));
    return button;
  }

  async perform(action) {
    if (this.busy || this.closed) return;
    this.busy = true; this.message = text("正在检查，请稍候…", "Checking…"); this.render();
    try { await action(); }
    catch (error) { this.message = error.message; }
    finally { this.busy = false; if (!this.closed) this.render(); }
  }

  async command(action, extra = {}) {
    const result = await this.plugin.runControlAction(action, {
      vault: this.plugin.vaultRoot(), ...extra
    }, { pythonOverride: this.python });
    if (result.code !== 0) throw new Error(result.stderr || result.stdout || "Core command failed");
    return JSON.parse(result.stdout);
  }

  async preview() {
    this.runtime = await this.probe(this.python);
    if (this.closed) return;
    this.python = this.runtime.python || this.python;
    this.plan = await this.command("onboard-plan");
    this.stage = this.plan.status === "ready" ? "connections" : "preview";
    this.message = this.plan.errors?.length ? this.plan.errors.join("\n") : "";
  }

  async verifyCore() {
    const core = await this.command("onboard-core");
    if (core.status !== "verified" || !core.authenticated) throw new Error(text("Core 连接未验证", "Core connection is unverified"));
    this.coreUrl = core.base_url;
    return core;
  }

  rememberPython() {
    const settings = this.plugin.settings;
    const local = installedVaultPython(this.plugin.vaultRoot(), settings.pythonRelativePath, process.platform);
    settings.preferVaultPython = Boolean(local && path.resolve(this.python) === local);
    settings.pythonExecutable = settings.preferVaultPython ? "python" : this.python;
  }

  async initialize() {
    // Persist the safe first-run default before starting a write operation.
    // Closing the modal or app must not leave a new vault's scheduler enabled.
    if (!this.plugin.hasWorkspace()) {
      this.plugin.settings.enabled = false;
      await this.plugin.saveSettings();
    }
    this.result = await this.command("onboard-apply", { digest: this.plan.digest });
    if (this.result.errors?.length) throw new Error(this.result.errors.join("\n"));
    this.rememberPython();
    if (this.result.initialized) this.plugin.settings.enabled = false;
    await this.plugin.loadWorkspaceTimezone();
    await this.plugin.saveSettings();
    if (this.closed) return;
    this.stage = "connections";
    this.message = text("资料库已初始化，自动调度暂未启用。", "Vault initialized. Automatic scheduling remains off.");
  }

  async prepareForm() {
    const result = await this.command("onboard-form");
    if (result.status === "needs-attention") {
      this.message = text(`录入表单需要合并，请保留个人修改：${(result.conflicts || []).join("、")}`, `Form needs merge review; keep personal edits: ${(result.conflicts || []).join(", ")}`);
      return;
    }
    if (result.status !== "prepared") {
      this.message = text("请先在 Obsidian 社区插件中安装并启用 Form Flow（至少 0.0.8），再点击此按钮。", "Install and enable Form Flow (at least 0.0.8), then try again.");
      return;
    }
    if (result.form?.reload_required) {
      const plugins = this.app.plugins;
      let reloaded = false;
      try {
        if (plugins?.getPlugin?.("form-flow") && typeof plugins.disablePlugin === "function" && typeof plugins.enablePlugin === "function") {
          await plugins.disablePlugin("form-flow");
          await plugins.enablePlugin("form-flow");
          reloaded = Boolean(plugins.getPlugin("form-flow"));
        }
      } catch (error) {
        console.warn("PaperFlow could not reload Form Flow", error);
      }
      if (!reloaded) {
        this.message = text("录入表单已配置。请重载 Form Flow 或重启 Obsidian，再打开添加论文表单。", "Form configured. Reload Form Flow or restart Obsidian before opening the paper import form.");
        return;
      }
    }
    this.message = text("录入表单已准备，请在 Form Flow 中打开添加论文表单。", "Form ready. Open the paper import form in Form Flow.");
  }

  render() {
    const el = this.contentEl;
    el.empty(); el.addClass("paperflow-setup");
    el.createEl("div", { cls: "paperflow-eyebrow", text: "PAPERFLOW / FIRST RUN" });
    el.createEl("h2", { text: text("建立你的论文工作台", "Set up your paper workspace") });
    el.createEl("p", { cls: "paperflow-setup-lead", text: text("从当前资料库开始，让论文、分析与个人笔记各归其位。", "Connect papers, analyses and personal notes in your current vault.") });
    const steps = el.createDiv({ cls: "paperflow-setup-steps" });
    for (const [key, label] of [["environment", "01 环境"], ["preview", "02 资料库"], ["connections", "03 连接"]]) {
      steps.createSpan({ text: label, cls: this.stage === key ? "is-active" : "" });
    }
    el.createEl("p", { cls: "paperflow-setup-path", text: this.plugin.vaultRoot() });
    if (this.message) el.createEl("p", { cls: "paperflow-setup-message", text: this.message });
    if (this.stage === "environment") {
      el.createEl("h3", { text: text("检测本机 Core", "Check local Core") });
      el.createEl("p", { text: text("选择已安装 PaperFlow Core 的 Python 环境。检测不会初始化资料库。", "Choose a Python environment with PaperFlow Core installed. This check does not initialize the vault.") });
      const input = el.createEl("input", { cls: "paperflow-setup-python", attr: { "aria-label": "Python executable" } });
      input.value = this.python; input.disabled = this.busy;
      input.addEventListener("input", () => { this.python = input.value.trim(); });
      this.button(el, text("检测并预览", "Check and preview"), () => this.preview(), true);
      el.createEl("p", { text: text("尚未安装 Core？安装发行包后，回到这里重新检测。两个插件本身不包含 Python 与 AI 服务。", "Install the Core release first if needed. The plugins do not bundle Python or an AI service.") });
      const guide = { win32: "windows", darwin: "macos", linux: "linux" }[process.platform] || "linux";
      el.createEl("a", { text: text("打开 Core 安装说明", "Core installation guide"), attr: { href: `https://github.com/threeyang3/PaperRead/blob/main/docs/installation/${guide}.md` } });
    } else if (this.stage === "preview") {
      el.createEl("h3", { text: text("确认初始化内容", "Review initialization") });
      el.createEl("p", { text: text(`将创建 ${this.plan.changes.length} 项配置、模板、Base 和入门页。保留已有笔记；执行前备份配置。`, `Create ${this.plan.changes.length} configuration, template, Base and welcome files. Existing notes stay intact; configuration is backed up first.`) });
      const list = el.createEl("ul", { cls: "paperflow-setup-preview" });
      for (const name of (this.plan.conflicts?.length ? this.plan.conflicts : this.plan.folders)) list.createEl("li", { text: name });
      if (this.plan.conflicts?.length) el.createEl("p", { text: text("检测到同名文件，初始化已阻止。请保留原文件并处理冲突后重新检测。", "Conflicting files prevent initialization. Resolve them and preview again.") });
      else this.button(el, text("初始化当前资料库", "Initialize this vault"), () => this.initialize(), true);
      this.button(el, text("重新检测", "Check again"), () => this.preview());
    } else {
      el.createEl("h3", { text: this.plan?.errors?.length
        ? text("已有资料库需要检查", "Existing workspace needs attention")
        : text("资料库已就绪，完成连接", "Vault ready — finish connections") });
      el.createEl("p", { text: text("接下来配置 AI、连接 Zotero，并导入第一篇论文。已有资料库不会再次初始化。", "Configure AI, pair Zotero and import your first paper. Existing workspaces are never reinitialized.") });
      this.button(el, text("启动 / 检查 Core", "Start / check Core"), async () => {
        await this.command("core-start");
        const core = await this.verifyCore();
        this.message = text(`Core 连接已验证：${core.base_url}`, `Core connection verified: ${core.base_url}`);
      });
      if (fs.existsSync(path.join(this.plugin.vaultRoot(), ".paperflow/runtime/desktop-install.json"))) {
        el.createEl("p", { text: text("Zotero 会连接安装器最近选择的论文库，可在 Zotero 设置 → PaperFlow 检查连接。", "Zotero connects to the vault selected during installation. Check the connection in Zotero Settings → PaperFlow.") });
      } else this.button(el, text("复制 Zotero 配对令牌", "Copy Zotero pairing token"), async () => {
        await this.verifyCore();
        const token = fs.readFileSync(path.join(this.plugin.vaultRoot(), ".paperflow/runtime/zotero-core-session.token"), "utf8").trim();
        await navigator.clipboard.writeText(token);
        this.message = text(`令牌已复制。打开 Zotero 设置 → PaperFlow，连接 ${this.coreUrl}。`, `Token copied. Open Zotero Settings → PaperFlow and connect to ${this.coreUrl}.`);
      });
      el.createEl("p", { text: text("手动录入请安装并启用 Form Flow；PDF++ 可选，用于 Obsidian PDF 选区标注。", "Install and enable Form Flow for manual entry. PDF++ is optional for PDF selection annotations.") });
      this.button(el, text("准备手动录入表单", "Prepare manual entry form"), () => this.prepareForm());
      this.button(el, text("配置 AI / 导入论文", "Configure AI / import papers"), async () => {
        this.rememberPython();
        await this.plugin.saveSettings();
        await this.plugin.activateControlCenter(); this.close();
      }, true);
    }
    const footer = el.createDiv({ cls: "paperflow-modal-actions" });
    this.button(footer, text("稍后继续", "Continue later"), async () => this.close());
  }
}

class PaperFlowConfirmModal extends Modal {
  constructor(app, options) {
    super(app);
    this.options = options;
  }

  onOpen() {
    const { contentEl } = this;
    contentEl.addClass("paperflow-confirm-modal");
    contentEl.createEl("div", {
      cls: "paperflow-eyebrow",
      text: text("外部写入确认", "External write confirmation")
    });
    contentEl.createEl("h2", { text: this.options.title });
    contentEl.createEl("p", { text: this.options.body });
    const actions = contentEl.createDiv({ cls: "paperflow-modal-actions" });
    const cancel = actions.createEl("button", {
      text: text("取消", "Cancel")
    });
    cancel.addEventListener("click", () => this.close());
    const confirm = actions.createEl("button", {
      cls: "mod-warning",
      text: this.options.confirmLabel
    });
    confirm.addEventListener("click", () => {
      this.close();
      void this.options.onConfirm();
    });
  }

  onClose() {
    this.contentEl.empty();
  }
}

class PaperFlowControlCenterView extends ItemView {
  constructor(leaf, plugin) {
    super(leaf);
    this.plugin = plugin;
    this.runtimeEls = {};
  }

  getViewType() {
    return CONTROL_VIEW_TYPE;
  }

  getDisplayText() {
    return text("PaperFlow 控制中心", "PaperFlow Control Center");
  }

  getIcon() {
    return "library-big";
  }

  async onOpen() {
    this.render();
    await this.sourceScheduleReady;
    this.registerInterval(window.setInterval(() => void this.refreshSourceSchedule?.(), 15000));
  }

  control() {
    return this.plugin.settings.controlCenter;
  }

  persist(key, value) {
    this.control()[key] = value;
    this.plugin.scheduleControlSettingsSave();
  }

  section(parent, number, title, subtitle, tone = "") {
    const card = parent.createDiv({
      cls: `paperflow-card ${tone}`.trim()
    });
    const header = card.createDiv({ cls: "paperflow-card-header" });
    header.createEl("span", {
      cls: "paperflow-card-index",
      text: number
    });
    const copy = header.createDiv();
    copy.createEl("h3", { text: title });
    copy.createEl("p", { text: subtitle });
    return card.createDiv({ cls: "paperflow-card-body" });
  }

  label(parent, title, description = "") {
    const wrapper = parent.createDiv({ cls: "paperflow-field" });
    const label = wrapper.createEl("label");
    label.createEl("span", { text: title });
    if (description) {
      label.createEl("small", { text: description });
    }
    return { wrapper, label };
  }

  textInput(parent, key, title, placeholder, options = {}) {
    const { wrapper, label } = this.label(
      parent,
      title,
      options.description || ""
    );
    const input = label.createEl("input");
    input.type = options.type || "text";
    input.placeholder = placeholder;
    input.value = String(this.control()[key] || "");
    input.autocomplete = "off";
    input.spellcheck = false;
    input.addEventListener("input", () => this.persist(key, input.value));
    return input;
  }

  selectInput(parent, key, title, options) {
    const { wrapper, label } = this.label(parent, title);
    const select = label.createEl("select");
    for (const [value, caption] of options) {
      const option = select.createEl("option", { text: caption });
      option.value = value;
    }
    select.value = String(this.control()[key]);
    select.addEventListener("change", () => this.persist(key, select.value));
    return select;
  }

  toggleInput(parent, key, title, description = "") {
    const row = parent.createEl("label", { cls: "paperflow-toggle-row" });
    const input = row.createEl("input");
    input.type = "checkbox";
    input.checked = Boolean(this.control()[key]);
    const copy = row.createDiv();
    copy.createEl("span", { text: title });
    if (description) copy.createEl("small", { text: description });
    input.addEventListener("change", () => this.persist(key, input.checked));
    return input;
  }

  button(parent, label, icon, action, payload = () => ({}), tone = "") {
    const button = parent.createEl("button", {
      cls: `paperflow-action ${tone}`.trim()
    });
    setIcon(button, icon);
    button.createSpan({ text: label });
    button.addEventListener("click", () => {
      if (action === "paper-analyze" && payload().provider === "gpt-pro") return this.plugin.importCopiedWebResult();
      if (action === "git-push" || action === "update-apply") {
        const update = action === "update-apply";
        new PaperFlowConfirmModal(this.app, {
          title: update
            ? text("应用已验证的 PaperFlow 更新？", "Apply the verified PaperFlow update?")
            : text("推送公共 Feed？", "Push the public Feed?"),
          body: text(
            update
              ? "PaperFlow 将先创建 Workspace 备份，再替换已暂存且 SHA256 验证通过的程序运行时，迁移 Workspace 并升级 Obsidian 插件。失败会恢复旧运行时；成功后需要重启 Obsidian。"
              : "PaperFlow 将再次验证 Feed 和隐私扫描，然后把本地 Feed 分支推送到 origin。此操作不会上传用户数据或 PDF，但会修改远程 GitHub 仓库。",
            update
              ? "PaperFlow will back up the Workspace, replace the staged SHA256-verified runtime, migrate the Workspace, and upgrade the Obsidian plugin. A failed finalization restores the previous runtime; success requires an Obsidian restart."
              : "PaperFlow will validate and privacy-scan the Feed again, then push its local branch to origin. This changes the remote GitHub repository."
          ),
          confirmLabel: update
            ? text("确认安全升级", "Confirm safe upgrade")
            : text("确认推送", "Confirm push"),
          onConfirm: () => this.plugin.runControlAction(action, payload())
        }).open();
        return;
      }
      if (action === "source-remove") {
        new PaperFlowConfirmModal(this.app, {
          title: text("移除这个订阅？", "Remove this subscription?"),
          body: text(
            "只移除本地订阅配置；已同步的不可变记录和用户数据保持不变。",
            "Only the local subscription configuration is removed. Synced immutable records and User Data remain."
          ),
          confirmLabel: text("确认移除", "Confirm removal"),
          onConfirm: () => this.plugin.runControlAction(action, payload())
        }).open();
        return;
      }
      void this.plugin.runControlAction(action, payload()).catch(() => {});
    });
    return button;
  }

  vaultButton(parent, label, icon, target, tone = "") {
    const button = parent.createEl("button", {
      cls: `paperflow-action ${tone}`.trim()
    });
    setIcon(button, icon);
    button.createSpan({ text: label });
    button.addEventListener("click", async () => {
      try {
        await this.app.workspace.openLinkText(target, "", true);
      } catch (error) {
        new Notice(
          text(
            `无法打开 ${label}：${error.message}`,
            `Could not open ${label}: ${error.message}`
          )
        );
      }
    });
    return button;
  }

  buttonRow(parent) {
    return parent.createDiv({ cls: "paperflow-action-row" });
  }

  automationToggle(parent, key, title, description = "", options = {}) {
    const row = parent.createEl("label", { cls: "paperflow-automation-toggle" });
    const input = row.createEl("input");
    input.type = "checkbox";
    input.checked = options.checked ?? Boolean(this.plugin.settings[key]);
    const copy = row.createDiv();
    copy.createEl("strong", { text: title });
    if (description) copy.createEl("small", { text: description });
    input.addEventListener("change", async () => {
      if (options.onChange) {
        await options.onChange(input.checked);
        return;
      }
      if (input.checked && options.confirmPublish) {
        input.checked = false;
        new PaperFlowConfirmModal(this.app, {
          title: text("启用无人值守公共发布？", "Enable unattended public publishing?"),
          body: text(
            "启用后，PaperFlow 会按固定间隔构建 Feed；只有验证、隐私扫描、固定 origin 和分支全部通过且内容确有变化时，才自动 commit 并 push。关闭开关可随时停止。",
            "PaperFlow will build the Feed on schedule. It commits and pushes only when validation, privacy scanning, the fixed origin/branch, and a real content change all pass. Turn this off at any time."
          ),
          confirmLabel: text("授权自动发布", "Authorize auto publishing"),
          onConfirm: async () => {
            this.plugin.settings[key] = true;
            await this.plugin.saveSettings();
            this.render();
          }
        }).open();
        return;
      }
      this.plugin.settings[key] = input.checked;
      await this.plugin.saveSettings();
      this.render();
    });
    return input;
  }

  automationNumber(parent, key, title, minimum = 5, options = {}) {
    const label = parent.createEl("label", { cls: "paperflow-automation-number" });
    label.createEl("span", { text: title });
    const input = label.createEl("input");
    input.type = "number";
    input.min = String(minimum);
    input.value = String(options.value ?? this.plugin.settings[key]);
    if (options.maximum) input.max = String(options.maximum);
    input.addEventListener("change", async () => {
      const value = Math.min(options.maximum ?? Infinity, Math.max(minimum, Math.trunc(Number(input.value) || minimum)));
      input.value = String(value);
      if (options.onChange) {
        await options.onChange(value);
        return;
      }
      this.plugin.settings[key] = value;
      await this.plugin.saveSettings();
    });
    return input;
  }

  async renderSubscriptionControls(container) {
    this.sourceScheduleContainer = container;
    const coreManaged = async () => await this.plugin.coreOwnsAutomation() || await this.plugin.subscriptionConfiguredForCore();
    let managedByCore = await coreManaged();
    if (this.sourceScheduleContainer !== container) return;
    let update = this.createSubscriptionControls(container, managedByCore);
    let refreshing = false;
    const refresh = async () => {
      if (refreshing) return;
      refreshing = true;
      try {
        const nextOwnerIsCore = await coreManaged();
        if (this.refreshSourceSchedule !== refresh || container.isConnected === false) return;
        if (nextOwnerIsCore !== managedByCore) {
          managedByCore = nextOwnerIsCore;
          container.empty();
          update = this.createSubscriptionControls(container, managedByCore);
        }
        await update();
      } finally {
        refreshing = false;
      }
    };
    this.refreshSourceSchedule = refresh;
    await update();
  }

  createSubscriptionControls(container, managedByCore) {
    const scheduleEndpoint = "/subscriptions/schedule";
    const toggleLabel = text("自动同步已启用订阅", "Automatically sync enabled sources");
    const intervalLabel = text("间隔（分钟）", "Interval (minutes)");
    let pending = null;
    const toggle = this.automationToggle(container, "sourceSyncEnabled", toggleLabel, "", managedByCore ? {
      checked: false,
      onChange: (enabled) => update(scheduleEndpoint, { enabled })
    } : {});
    const interval = this.automationNumber(container, "sourceSyncIntervalMinutes", intervalLabel, managedByCore ? 1 : 5, managedByCore ? {
      value: "",
      maximum: 1440,
      onChange: (minutes) => update(scheduleEndpoint, { interval_minutes: minutes })
    } : {});
    const sync = this.buttonRow(container).createEl("button", { cls: "paperflow-action" });
    setIcon(sync, "refresh-cw");
    sync.createSpan({ text: text("立即同步", "Sync now") });
    const status = container.createEl("small", { cls: "paperflow-track-status" });
    if (!managedByCore) {
      sync.addEventListener("click", () => void this.plugin.runJob("source-sync", "manual"));
      return () => status.setText(`${text("最近", "Last")}: ${this.plugin.settings.runtime.lastSourceSyncAt || "—"}`);
    }

    const formatTime = (timestamp) => {
      const value = Date.parse(timestamp);
      if (!Number.isFinite(value)) return "—";
      const clock = workspaceClock(new Date(value), DEFAULT_TIME_ZONE);
      return `${clock.date} ${clock.time}`;
    };
    const show = (state) => {
      toggle.disabled = !state;
      interval.disabled = !state;
      sync.disabled = !state || !state.has_sources || state.running;
      if (!state) {
        status.setText(text("Core 同步状态不可用", "Core sync status unavailable"));
        return;
      }
      toggle.checked = state.enabled;
      if (globalThis.document?.activeElement !== interval) interval.value = String(state.interval_minutes);
      const label = state.error ? text("订阅同步出现错误", "Subscription sync error")
        : state.running ? text("正在同步", "Syncing")
        : !state.has_sources ? text("没有启用的订阅源", "No enabled sources")
        : state.active ? text("自动同步已开启", "Automatic sync on")
        : state.enabled ? text("自动同步未运行", "Automatic sync inactive")
        : text("自动同步已暂停", "Automatic sync paused");
      status.setText(`${label} · ${text("最近", "Last")} ${formatTime(state.last_sync_at)} · ${text("下次", "Next")} ${formatTime(state.next_sync_at)}`);
    };
    const update = (endpoint, data) => {
      if (!endpoint && pending) return pending;
      const request = Promise.resolve(pending).then(async () => {
        let state = null;
        try {
          if (endpoint) await this.plugin.coreRequest(endpoint, data);
          state = await this.plugin.coreRequest(scheduleEndpoint);
        } catch {
          // Keep controls unavailable until a subsequent successful refresh.
        }
        if (pending === request) {
          pending = null;
          show(state?.owner === "core" ? state : null);
        }
      });
      pending = request;
      if (endpoint) toggle.disabled = interval.disabled = sync.disabled = true;
      return request;
    };

    toggle.disabled = interval.disabled = sync.disabled = true;
    sync.addEventListener("click", () => update(`${scheduleEndpoint}/sync`, {}));
    return update;
  }

  renderAutomationOrchestrator(container) {
    const header = container.createDiv({ cls: "paperflow-section-heading paperflow-automation-heading" });
    header.createEl("span", { text: text("OBSIDIAN 内部自动化", "OBSIDIAN-NATIVE AUTOMATION") });
    header.createEl("h2", { text: text("三条自动化轨道", "Three automation tracks") });
    const grid = container.createDiv({ cls: "paperflow-automation-grid" });

    const source = grid.createDiv({ cls: "paperflow-automation-track is-source" });
    source.createEl("span", { cls: "paperflow-track-index", text: "01 / SYNC" });
    source.createEl("h3", { text: text("指定订阅同步", "Selected source sync") });
    source.createEl("p", {
      text: text(
        "按间隔同步所有已启用订阅；在订阅管理中可逐源启用、禁用和设置信任级别。",
        "Sync all enabled sources on schedule; enable, disable, and set trust per source in subscription management."
      )
    });
    this.refreshSourceSchedule = null;
    this.sourceScheduleReady = this.renderSubscriptionControls(source.createDiv());

    const publish = grid.createDiv({ cls: "paperflow-automation-track is-publish" });
    publish.createEl("span", { cls: "paperflow-track-index", text: "02 / PUBLISH" });
    publish.createEl("h3", { text: text("数据源自动发布", "Automatic source publishing") });
    publish.createEl("p", {
      text: text(
        "只向固定 PaperRead origin 发布；无变化不提交，任一安全门失败即停止。",
        "Publish only to the fixed PaperRead origin; no change means no commit, and any failed safety gate stops the run."
      )
    });
    this.automationToggle(
      publish,
      "autoPublishEnabled",
      text("授权自动构建并 Push", "Authorize automatic build and push"),
      "",
      { confirmPublish: true }
    );
    this.automationNumber(
      publish,
      "autoPublishIntervalMinutes",
      text("间隔（分钟）", "Interval (minutes)")
    );
    const publishActions = this.buttonRow(publish);
    const publishNow = publishActions.createEl("button", { cls: "paperflow-action" });
    setIcon(publishNow, "cloud-upload");
    publishNow.createSpan({ text: text("安全发布一次", "Run safe publish") });
    publishNow.addEventListener("click", () => {
      new PaperFlowConfirmModal(this.app, {
        title: text("执行一次安全发布？", "Run one safe publication?"),
        body: text(
          "将执行构建、验证、隐私扫描、差异检查，并在有变化时 commit/push 固定远端。",
          "Build, validation, privacy scan, and diff checks will run; changes are committed and pushed only to the fixed remote."
        ),
        confirmLabel: text("确认发布", "Confirm publish"),
        onConfirm: () => this.plugin.runJob("publish-auto", "manual")
      }).open();
    });
    publish.createEl("small", {
      cls: "paperflow-track-status",
      text: `${text("最近", "Last")}: ${this.plugin.settings.runtime.lastPublishAt || "—"}`
    });

    const update = grid.createDiv({ cls: "paperflow-automation-track is-update" });
    update.createEl("span", { cls: "paperflow-track-index", text: "03 / UPDATE" });
    update.createEl("h3", { text: text("发现并安全升级", "Discover and safely upgrade") });
    update.createEl("p", {
      text: text(
        "定时检查固定 GitHub Releases；可自动下载并校验，应用升级始终需要确认。",
        "Check the fixed GitHub Releases source; verified staging may be automatic, but applying an upgrade always requires confirmation."
      )
    });
    this.textInput(
      update,
      "updateRepository",
      text("版本发布仓库", "Release repository"),
      "https://github.com/owner/PaperFlow"
    );
    this.automationToggle(
      update,
      "updateCheckEnabled",
      text("自动检查并暂存", "Automatically check and stage")
    );
    this.toggleInput(
      update,
      "updateAutoStage",
      text("发现新版后自动下载并校验", "Automatically download and verify new releases")
    );
    this.automationNumber(
      update,
      "updateCheckIntervalMinutes",
      text("间隔（分钟）", "Interval (minutes)"),
      30
    );
    const updateActions = this.buttonRow(update);
    this.button(
      updateActions,
      text("保存更新源", "Save update source"),
      "save",
      "update-save",
      () => ({
        repository: this.control().updateRepository,
        autoCheck: this.plugin.settings.updateCheckEnabled,
        autoStage: this.control().updateAutoStage
      })
    );
    this.button(updateActions, text("检查", "Check"), "search-check", "update-check");
    this.button(updateActions, text("下载并校验", "Stage verified"), "package-down", "update-stage");
    this.button(updateActions, text("确认升级", "Apply update"), "circle-arrow-up", "update-apply", () => ({}), "primary");
    update.createEl("small", {
      cls: "paperflow-track-status",
      text: this.plugin.settings.runtime.updateAvailableVersion
        ? text(
            `可升级至 ${this.plugin.settings.runtime.updateAvailableVersion}`,
            `Update ${this.plugin.settings.runtime.updateAvailableVersion} is ready`
          )
        : `${text("最近检查", "Last check")}: ${this.plugin.settings.runtime.lastUpdateCheckAt || "—"}`
    });
  }

  taskEntry(parent, eyebrow, title, description, icon, options) {
    const entry = parent.createDiv({ cls: "paperflow-task-entry" });
    const heading = entry.createDiv({ cls: "paperflow-task-entry-heading" });
    const mark = heading.createDiv({ cls: "paperflow-task-entry-icon" });
    setIcon(mark, icon);
    const copy = heading.createDiv();
    copy.createEl("span", { text: eyebrow });
    copy.createEl("strong", { text: title });
    entry.createEl("p", { text: description });
    const actions = this.buttonRow(entry);
    if (options.onClick) {
      const button = actions.createEl("button", { cls: "paperflow-action" });
      setIcon(button, options.actionIcon);
      button.createSpan({ text: options.label });
      button.addEventListener("click", options.onClick);
    } else if (options.target) {
      this.vaultButton(actions, options.label, options.actionIcon, options.target);
    } else {
      this.button(
        actions,
        options.label,
        options.actionIcon,
        options.action,
        options.payload || (() => ({}))
      );
    }
    return entry;
  }

  renderTaskShelf(container) {
    const shelf = container.createDiv({ cls: "paperflow-task-shelf" });
    this.taskEntry(
      shelf,
      text("收集", "COLLECT"),
      text("添加论文", "Add a paper"),
      text("从链接、DOI、PDF 或 arXiv ID 开始", "Start from a URL, DOI, PDF, or arXiv ID"),
      "plus-circle",
      {
        label: text("填写导入信息", "Enter paper details"),
        actionIcon: "arrow-up-right",
        target: "90 System/Forms/Add Paper"
      }
    );
    this.taskEntry(
      shelf,
      text("发现", "DISCOVER"),
      text("发现新论文", "Discover papers"),
      text("按已保存主题抓取新的候选论文", "Fetch new candidates from saved topics"),
      "radar",
      {
        label: text("开始发现", "Run discovery"),
        actionIcon: "play",
        action: "discover"
      }
    );
    this.taskEntry(
      shelf,
      text("资料库", "LIBRARY"),
      text("浏览论文库", "Browse the library"),
      text("筛选未读、高价值和最近导入论文", "Filter unread, high-value, and recent papers"),
      "library",
      {
        label: text("打开论文库", "Open library"),
        actionIcon: "arrow-up-right",
        target: "00 Dashboard/Bases/Paper Library.base"
      }
    );
    this.taskEntry(
      shelf,
      text("阅读", "READ"),
      text("继续阅读", "Continue reading"),
      text("查看待读项目并推进阅读状态", "Review queued papers and advance reading status"),
      "book-open",
      {
        label: text("打开阅读队列", "Open reading queue"),
        actionIcon: "arrow-up-right",
        target: "00 Dashboard/Bases/Reading Queue.base"
      }
    );
    this.taskEntry(
      shelf,
      text("标注", "ANNOTATE"),
      text("标注当前 PDF", "Annotate the current PDF"),
      text("优先读取 PDF++ 选区；不可用时明确退化到页码与手填文本", "Prefer the PDF++ selection; otherwise fall back explicitly to a page and manual text"),
      "highlighter",
      {
        label: text("创建标注", "Create annotation"),
        actionIcon: "message-square-plus",
        onClick: () => void this.plugin.openAnnotationModal({ preferSelection: true })
      }
    );
    this.taskEntry(
      shelf,
      text("复现", "REPRODUCE"),
      text("推进复现", "Reproduce results"),
      text("查看需要复现、验证或补充实验的论文", "Review papers needing reproduction or validation"),
      "flask-conical",
      {
        label: text("打开复现队列", "Open reproduction queue"),
        actionIcon: "arrow-up-right",
        target: "00 Dashboard/Bases/Reproduction Queue.base"
      }
    );
    this.taskEntry(
      shelf,
      text("回顾", "REVIEW"),
      text("每日研究回顾", "Daily research review"),
      text("处理 Inbox、生成简报并检查当日导入", "Process Inbox, build a brief, and inspect today's intake"),
      "calendar-check",
      {
        label: text("打开每日导入", "Open daily intake"),
        actionIcon: "arrow-up-right",
        target: "00 Dashboard/Bases/Daily Intake.base"
      }
    );
  }

  render() {
    const container = this.contentEl || this.containerEl;
    container.empty();
    container.addClass("paperflow-control-center");

    const hero = container.createDiv({ cls: "paperflow-control-hero" });
    const titleBlock = hero.createDiv();
    titleBlock.createEl("div", {
      cls: "paperflow-eyebrow",
      text: text("PAPERFLOW / 研究工作台", "PAPERFLOW / RESEARCH WORKSPACE")
    });
    titleBlock.createEl("h1", {
      text: text("今天想做什么？", "What would you like to do?")
    });
    titleBlock.createEl("p", {
      text: text(
        "从当前研究目标进入：收集、发现、阅读、分析、复现、回顾与 Agent 配置互相独立；工作台会随 PaperFlow 能力继续扩展。",
        "Enter from your current research goal. Collection, discovery, reading, analysis, reproduction, review, and Agent configuration are independent, and the workspace can grow with PaperFlow."
      )
    });
    const seal = hero.createDiv({ cls: "paperflow-hero-seal" });
    seal.createEl("span", { text: "PF" });
    seal.createEl("small", { text: "LOCAL FIRST" });

    const badges = container.createDiv({
      cls: "paperflow-badge-row paperflow-status-row"
    });
    for (const [label, value, tone] of [
      [text("自动化", "Automation"), this.plugin.settings.enabled ? "ON" : "OFF", "live"],
      [text("每日任务", "Daily run"), this.plugin.settings.dailyLocalTime, "safe"],
      [text("当前 Agent", "Active Agent"), this.control().aiProvider.toUpperCase(), "neutral"],
      [text("工具权限", "Tool access"), text("只读暂存区", "STAGED READ-ONLY"), "safe"]
    ]) {
      const badge = badges.createDiv({ cls: `paperflow-badge ${tone}` });
      badge.createEl("span", { text: label });
      badge.createEl("strong", { text: value });
    }

    this.renderTaskShelf(container);

    const quick = container.createDiv({ cls: "paperflow-quick-strip" });
    quick.createEl("span", {
      cls: "paperflow-quick-label",
      text: text("立即执行", "RUN NOW")
    });
    this.button(quick, text("处理 Inbox", "Process Inbox"), "inbox", "inbox");
    this.button(quick, text("生成今日简报", "Run daily brief"), "calendar-clock", "daily");
    this.button(quick, text("补齐论文图片", "Extract paper figures"), "images", "paper-visuals");
    this.vaultButton(
      quick,
      text("导入请求", "Import requests"),
      "list-todo",
      "00 Dashboard/Bases/Paper Requests.base"
    );
    this.button(quick, text("运行状态", "Run status"), "activity", "status");
    this.button(quick, text("数据健康", "Data health"), "heart-pulse", "health");
    const reading = quick.createEl("button", {
      text: text("打开阅读工作区", "Open reading workspace")
    });
    reading.addClass("paperflow-button");
    reading.addEventListener("click", () => {
      void this.plugin.openPaperReadingWorkspace().catch((error) => {
        new Notice(error.message, 10000);
      });
    });
    const annotate = quick.createEl("button", {
      text: text("标注当前 PDF", "Annotate current PDF")
    });
    annotate.addClass("paperflow-button");
    annotate.addEventListener("click", () => {
      void this.plugin.openAnnotationModal({ preferSelection: true });
    });

    const featureNav = container.createDiv({ cls: "paperflow-feature-nav" });
    for (const [label, target] of [
      [text("阅读", "Reading"), "00 Dashboard/Bases/Paper Library.base"],
      [text("标注", "Annotations"), "00 Dashboard/Bases/Annotations.base"],
      [text("评审", "Reviews"), "00 Dashboard/Bases/Reviews.base"],
      [text("社区", "Community"), "00 Dashboard/Bases/Community Contributions.base"],
      [text("发布贡献", "Publish Contributions"), "00 Dashboard/Bases/Publication Outbox.base"]
    ]) {
      const button = featureNav.createEl("button", { text: label });
      button.addEventListener("click", () => void this.app.workspace.openLinkText(target, "", false));
    }

    const focusHeader = container.createDiv({ cls: "paperflow-section-heading" });
    focusHeader.createEl("span", { text: text("执行与配置", "EXECUTE & CONFIGURE") });
    focusHeader.createEl("h2", {
      text: text("需要输入的任务", "Tasks that need your input")
    });

    const grid = container.createDiv({
      cls: "paperflow-control-grid paperflow-primary-grid"
    });
    this.renderPaperCard(grid);
    this.renderAnalyzeCard(grid);
    this.renderAiCard(grid);
    this.renderWorkspaceArtifactsCard(grid);
    this.renderActivityCard(grid);

    const advanced = container.createEl("details", {
      cls: "paperflow-advanced-tools"
    });
    const summary = advanced.createEl("summary");
    summary.createEl("span", { text: text("高级工具", "Advanced tools") });
    summary.createEl("small", {
      text: text(
        "Feed 订阅、公共发布、迁移与系统维护",
        "Feed subscriptions, publishing, migration, and maintenance"
      )
    });
    this.renderAutomationOrchestrator(advanced);
    const advancedGrid = advanced.createDiv({
      cls: "paperflow-control-grid"
    });
    this.renderSubscriptionCard(advancedGrid);
    this.renderPublishCard(advancedGrid);
    this.renderMaintenanceCard(advancedGrid);
    this.updateRuntime();
  }

  renderPaperCard(grid) {
    const body = this.section(
      grid,
      text("论文入口", "PAPER INPUT"),
      text("添加 / 抓取论文", "Add or collect a paper"),
      text("粘贴 arXiv、DOI、PDF 或论文网页", "Paste an arXiv ID, DOI, PDF, or paper page"),
      "paperflow-card-accent"
    );
    this.textInput(
      body,
      "paperValue",
      text("论文链接或 ID", "Paper URL or ID"),
      "https://arxiv.org/abs/..."
    );
    const compact = body.createDiv({ cls: "paperflow-field-pair" });
    this.selectInput(compact, "paperPriority", text("优先级", "Priority"), [
      ["1", "1"], ["2", "2"], ["3", "3"], ["4", "4"], ["5", "5"]
    ]);
    this.toggleInput(
      compact,
      "paperUseAi",
      text("立即进行 AI 分析", "Analyze with AI now")
    );
    const actions = this.buttonRow(body);
    this.button(
      actions,
      text("加入 PaperFlow", "Add to PaperFlow"),
      "plus",
      "paper-add",
      () => ({
        value: this.control().paperValue,
        priority: this.control().paperPriority,
        ai: this.control().paperUseAi
      }),
      "primary"
    );
  }

  renderAnalyzeCard(grid) {
    const body = this.section(
      grid,
      text("分析", "ANALYSIS"),
      text("精读与追问", "Analysis and follow-ups"),
      text(
        "打开论文主页或 PDF 查看精读。立即精读、继续追问和队列管理请在 Zotero 控制中心操作。",
        "Open a paper hub or PDF to read its analysis. Start a reading, ask follow-up questions and manage the queue in the Zotero control center."
      ),
      "paperflow-card-blue"
    );
    const handoff = this.buttonRow(body);
    const view = handoff.createEl("button", { cls: "paperflow-action primary",
      text: text("查看精读", "View analysis") });
    view.addEventListener("click", () => this.plugin.openCurrentReading());
    const paste = handoff.createEl("button", { cls: "paperflow-action",
      text: text("导入已复制的 GPT Pro 回复", "Import copied GPT Pro reply") });
    paste.addEventListener("click", () => this.plugin.importCopiedWebResult());
    const manual = body.createEl("details");
    manual.createEl("summary", { text: text("手动复制与文件导入", "Manual prompts and file import") });
    this.selectInput(manual, "webProvider", text("GPT Pro 网页服务", "GPT Pro web service"), WEB_ANALYSIS_PROVIDERS);
    const manualActions = this.buttonRow(manual);
    const prepare = manualActions.createEl("button", { cls: "paperflow-action",
      text: text("复制当前论文的 GPT Pro 提示词", "Copy GPT Pro prompt for current paper") });
    prepare.addEventListener("click", () => this.plugin.copyWebPrompt(this.control().webProvider));
    const receive = manualActions.createEl("button", { cls: "paperflow-action",
      text: text("导入 JSON 文件", "Import JSON file") });
    receive.addEventListener("click", () => this.plugin.pickWebResult());
    const web = body.createEl("details");
    web.createEl("summary", { text: text("ReadPaper 仓库与其他分析后端", "ReadPaper repository and other providers") });
    this.textInput(
      web,
      "analyzePaperUid",
      "Paper UID",
      "arxiv:2607.15275"
    );
    this.selectInput(
      web,
      "analyzeProvider",
      text("分析后端", "Analysis provider"),
      [
        ["configured", text("使用已保存设置", "Use saved settings")],
        ["gpt-pro", text("GPT Pro（导入已复制回复）", "GPT Pro (import copied reply)")],
        ...aiProviderOptions()
      ]
    );
    const actions = this.buttonRow(web);
    this.button(
      actions,
      text("开始分析", "Analyze paper"),
      "sparkles",
      "paper-analyze",
      () => ({
        paperUid: this.control().analyzePaperUid,
        provider: this.control().analyzeProvider
      }),
      "primary"
    );
    this.button(
      actions,
      text("查看运行状态", "Check status"),
      "activity",
      "status"
    );
    const paper = () => ({ paperUid: String(this.control().analyzePaperUid || "").trim() });
    this.textInput(web, "readpaperRepository", text("本机 ReadPaper 仓库目录", "Local ReadPaper repository"), "",
      { description: text("从目录复制 Paper UID，可把归档 PDF 加入当前库，再导入网页分析。",
        "Copy a Paper UID from the catalog to add the archived PDF to this vault and import its web analysis.") });
    const repo = () => ({ repository: this.control().readpaperRepository, vault: this.plugin.vaultRoot() });
    const actionsRepo = this.buttonRow(web);
    this.button(actionsRepo, text("开启归档 PDF 和解读自动同步", "Auto-sync archived PDFs and reading materials"), "refresh-cw", "readpaper-auto-enable",
      () => ({ ...repo(), provider: this.control().webProvider }));
    this.button(actionsRepo, text("暂停自动同步", "Pause auto-sync"), "pause", "readpaper-auto-pause", repo);
    this.button(actionsRepo, text("查看自动同步状态", "View auto-sync status"), "activity", "readpaper-auto-status", repo);
    const writeback = actionsRepo.createEl("button", { cls: "paperflow-action", text: text("将已复制的追问写入本机 ReadPaper", "Save copied follow-up to local ReadPaper") });
    writeback.addEventListener("click", () => {
      const repository = String(this.control().readpaperRepository || "").trim();
      if (!repository) return new Notice(text("先填写本机 ReadPaper 目录。", "Enter the local ReadPaper directory first."));
      return this.plugin.importCopiedWebResult(repository);
    });
    this.button(actionsRepo, text("重试待写回", "Retry pending exports"), "rotate-ccw", "readpaper-retry", repo);
    const sync = actionsRepo.createEl("button", { cls: "paperflow-action", text: text("同步并打开论文目录", "Sync and open paper catalog") });
    sync.addEventListener("click", async () => {
      try {
        const run = await this.plugin.runControlAction("readpaper-sync", repo());
        if (run.code !== 0) return;
        const { index_path } = JSON.parse(run.stdout);
        if (index_path) await this.app.workspace.openLinkText(index_path, "", true);
      } catch (error) { new Notice(String(error.message || error)); }
    });
    this.button(actionsRepo, text("检查本机文库与发布状态", "Check local archive and publishing"), "activity", "readpaper-health", repo);
    this.button(actionsRepo, text("核验并恢复本篇同步", "Verify and restore sync for this paper"), "file-check", "readpaper-recheck",
      () => ({ ...paper(), ...repo() }));
    this.button(actionsRepo, text("从档案加入这篇论文", "Add this archived paper"), "file-plus", "readpaper-add",
      () => ({ ...paper(), ...repo() }));
    this.button(actionsRepo, text("导入本篇仓库分析", "Import this paper’s repository analysis"), "file-down", "readpaper-import",
      () => ({ ...paper(), ...repo(), provider: this.control().webProvider }));
  }

  renderAiCard(grid) {
    const body = this.section(
      grid,
      text("Agent", "AGENT"),
      text("设置执行 Agent", "Configure an execution Agent"),
      text(
        "配置用途、模型与推理强度；凭证保持不变",
        "Choose purpose, model, and reasoning effort; credentials remain untouched"
      )
    );
    const pair = body.createDiv({ cls: "paperflow-field-pair" });
    this.selectInput(pair, "aiProfile", "Profile", AI_PROFILE_OPTIONS);
    const providers = aiProviderOptions();
    if (this.control().aiProvider === "chatgpt-web") {
      providers.unshift(["chatgpt-web", text("旧网页设置（请转到 GPT Pro）", "Legacy web setting (use GPT Pro)")]);
    }
    this.selectInput(pair, "aiProvider", "Provider", providers);
    this.textInput(
      body,
      "aiModel",
      text("模型", "Model"),
      text("留空使用后端配置的模型", "Blank uses the provider’s configured model")
    );
    this.selectInput(
      body,
      "aiReasoningEffort",
      text("Codex 推理强度", "Codex reasoning effort"),
      [
        ["", text("使用 CLI 默认值", "Use CLI default")],
        ["low", text("低", "Low")],
        ["medium", text("中", "Medium")],
        ["high", text("高", "High")],
        ["xhigh", text("极高", "Extra high")],
        ["max", text("最高", "Maximum")]
      ]
    );
    const tools = body.createDiv({ cls: "paperflow-agent-boundary" });
    tools.createEl("strong", {
      text: text("工具与数据边界", "Tool and data boundary")
    });
    tools.createEl("p", {
      text: text(
        "固定为只读暂存区。Codex 使用 read-only sandbox；Claude 禁用全部工具。Agent 不可写入 Vault，也不会运行论文或仓库中的脚本。",
        "Locked to staged read-only input. Codex uses a read-only sandbox; Claude has all tools disabled. Agents cannot write to the Vault or run paper/repository scripts."
      )
    });
    tools.createEl("p", {
      text: text(
        "OpenAI 兼容 API 将提取的论文文本发送到配置的 HTTPS 服务，从进程环境读取凭证。",
        "The OpenAI-compatible API sends extracted paper text to the configured HTTPS service and reads its key from the process environment."
      )
    });
    const policy = body.createDiv({ cls: "paperflow-field-pair" });
    this.textInput(
      policy,
      "aiTimeout",
      text("超时（秒）", "Timeout (seconds)"),
      "1800",
      { type: "number" }
    );
    this.selectInput(
      policy,
      "aiReanalyzeWhen",
      text("重新分析条件", "Reanalyze when"),
      [
        ["identity-changed", text("身份变化", "Identity changed")],
        ["never", text("从不", "Never")],
        ["always", text("总是", "Always")]
      ]
    );
    this.toggleInput(
      body,
      "aiFallback",
      text("允许 fallback", "Allow fallback"),
      text("失败时转到 fallback_analysis", "Use fallback_analysis after failure")
    );
    this.toggleInput(
      body,
      "aiReuseFeed",
      text("复用订阅 Feed 分析", "Reuse subscribed Feed analysis")
    );
    const actions = this.buttonRow(body);
    this.button(
      actions,
      text("保存 Agent 设置", "Save Agent settings"),
      "save",
      "ai-save",
      () => ({
        profile: this.control().aiProfile,
        provider: this.control().aiProvider,
        model: this.control().aiModel,
        timeout: this.control().aiTimeout,
        reasoningEffort: this.control().aiReasoningEffort,
        fallback: this.control().aiFallback,
        reuseFeed: this.control().aiReuseFeed,
        reanalyzeWhen: this.control().aiReanalyzeWhen
      }),
      "primary"
    );
    this.button(
      actions,
      text("测试配置", "Test profile"),
      "flask-conical",
      "ai-test",
      () => ({ profile: this.control().aiProfile })
    );
    this.button(actions, text("探测 Provider", "Probe providers"), "scan-search", "ai-providers");
  }

  renderSubscriptionCard(grid) {
    const body = this.section(
      grid,
      "03",
      text("GitHub Feed 订阅", "GitHub Feed subscriptions"),
      text("远程只读、禁用 Git hooks、校验 Schema 与哈希", "Read-only remote data with hooks, schema, and hashes controlled"),
      "paperflow-card-blue"
    );
    this.textInput(
      body,
      "sourceUrl",
      "GitHub URL",
      "https://github.com/owner/paperflow-feed"
    );
    this.textInput(
      body,
      "sourceName",
      text("本地订阅名称", "Local source name"),
      "community-feed"
    );
    this.selectInput(
      body,
      "sourceTrust",
      text("信任级别", "Trust level"),
      [
        ["metadata-and-ai", text("元数据与 AI", "Metadata and AI")],
        ["metadata-only", text("仅元数据", "Metadata only")],
        ["disabled", text("禁用", "Disabled")]
      ]
    );
    const actions = this.buttonRow(body);
    this.button(
      actions,
      text("添加订阅", "Add source"),
      "rss",
      "source-add",
      () => ({ url: this.control().sourceUrl, name: this.control().sourceName }),
      "primary"
    );
    this.button(
      actions,
      text("检查 Feed", "Inspect Feed"),
      "shield-check",
      "source-inspect",
      () => ({ name: this.control().sourceName })
    );
    this.button(
      actions,
      text("同步此源", "Sync source"),
      "refresh-cw",
      "source-sync",
      () => ({ name: this.control().sourceName })
    );
    this.button(actions, text("同步全部", "Sync all"), "refresh-ccw", "source-sync-all");
    this.button(
      actions,
      text("应用信任级别", "Apply trust"),
      "shield",
      "source-trust",
      () => ({
        name: this.control().sourceName,
        mode: this.control().sourceTrust
      })
    );
    this.button(
      actions,
      text("禁用", "Disable"),
      "pause",
      "source-disable",
      () => ({ name: this.control().sourceName })
    );
    this.button(
      actions,
      text("移除", "Remove"),
      "trash-2",
      "source-remove",
      () => ({ name: this.control().sourceName }),
      "danger"
    );
    this.button(actions, text("列出订阅", "List sources"), "list-tree", "source-list");
    this.button(actions, text("订阅状态", "Source status"), "radio-tower", "source-status");
  }

  renderPublishCard(grid) {
    const body = this.section(
      grid,
      "04",
      text("发布与 Git", "Publish & Git"),
      text("构建 → 验证 → 隐私扫描 → 提交 → 明确确认后推送", "Build → validate → privacy scan → commit → confirmed push"),
      "paperflow-card-dark"
    );
    body.createEl("div", {
      cls: "paperflow-caution",
      text: text(
        "许可证、feed_id 与发布者信息未配置时，构建会被后端阻止。",
        "The backend blocks builds until licensing, feed_id, and publisher metadata are configured."
      )
    });
    const identity = body.createDiv({ cls: "paperflow-field-pair" });
    this.textInput(
      identity,
      "publishFeedId",
      "Feed ID",
      "robotics-reading-feed"
    );
    this.textInput(
      identity,
      "publishName",
      text("Feed 名称", "Feed name"),
      "Robotics Reading Feed"
    );
    const publisher = body.createDiv({ cls: "paperflow-field-pair" });
    this.textInput(
      publisher,
      "publisherName",
      text("发布者名称", "Publisher name"),
      text("个人或组织名称", "Person or organization")
    );
    this.textInput(
      publisher,
      "publisherUrl",
      text("发布者 HTTPS URL（可空）", "Publisher HTTPS URL (optional)"),
      "https://example.org"
    );
    const policy = body.createDiv({ cls: "paperflow-field-pair" });
    this.textInput(
      policy,
      "dataLicense",
      text("数据许可证（由你决定）", "Data licence (your decision)"),
      "SPDX-or-custom-licence-id",
      {
        description: text(
          "PaperFlow 不会替你选择许可证。",
          "PaperFlow does not choose a licence for you."
        )
      }
    );
    this.textInput(
      policy,
      "publishBranch",
      text("Git 分支", "Git branch"),
      "main"
    );
    this.textInput(
      body,
      "publishRemote",
      text("公共 Feed GitHub 仓库", "Public Feed GitHub repository"),
      "https://github.com/owner/paperflow-feed"
    );
    this.textInput(
      body,
      "commitMessage",
      text("提交说明", "Commit message"),
      "Update PaperFlow Feed"
    );
    const prepare = this.buttonRow(body);
    this.button(
      prepare,
      text("保存发布配置", "Save publishing config"),
      "save",
      "publish-configure",
      () => ({
        feedId: this.control().publishFeedId,
        name: this.control().publishName,
        publisherName: this.control().publisherName,
        publisherUrl: this.control().publisherUrl,
        dataLicense: this.control().dataLicense,
        branch: this.control().publishBranch,
        remote: this.control().publishRemote
      }),
      "primary"
    );
    this.button(prepare, text("发布计划", "Plan"), "list-todo", "publish-plan");
    this.button(prepare, text("构建 Feed", "Build Feed"), "package-plus", "publish-build");
    this.button(prepare, text("验证", "Validate"), "badge-check", "publish-validate");
    this.button(prepare, text("隐私扫描", "Privacy scan"), "shield-alert", "publish-scan");
    this.button(prepare, text("本地快照", "Local snapshot"), "package-check", "publish-snapshot");
    const git = this.buttonRow(body);
    this.button(
      git,
      text("初始化 Git", "Initialize Git"),
      "git-branch",
      "git-init",
      () => ({ remote: this.control().publishRemote })
    );
    this.button(git, "Git status", "git-compare-arrows", "git-status");
    this.button(
      git,
      text("提交", "Commit"),
      "git-commit-horizontal",
      "git-commit",
      () => ({ message: this.control().commitMessage })
    );
    this.button(
      git,
      text("上传 / Push", "Upload / Push"),
      "cloud-upload",
      "git-push",
      () => ({}),
      "danger"
    );
  }

  renderMaintenanceCard(grid) {
    const body = this.section(
      grid,
      "05",
      text("维护与安全", "Maintenance & safety"),
      text("备份、迁移验证与只读预览", "Backup, migration verification, and read-only previews")
    );
    const actions = this.buttonRow(body);
    this.button(actions, text("Workspace 备份", "Workspace backup"), "archive", "workspace-backup");
    this.button(actions, "Workspace info", "info", "workspace-info");
    this.button(actions, text("验证 Workspace", "Validate workspace"), "badge-check", "workspace-validate");
    this.button(actions, text("修复预览", "Repair preview"), "wrench", "workspace-repair-preview");
    this.button(actions, text("迁移状态", "Migration status"), "route", "migrate-status");
    this.button(actions, text("迁移计划", "Migration plan"), "map", "migrate-plan");
    this.button(actions, text("验证迁移", "Verify migration"), "list-checks", "migrate-verify");
    this.button(actions, text("验证路径", "Validate paths"), "folder-check", "paths-validate");
    this.button(actions, text("路径预览", "Path preview"), "folders", "paths-preview");
    this.button(actions, text("渲染预览", "Render preview"), "eye", "render-preview");
    this.button(actions, text("全量验证", "Validate all"), "shield-check", "validate-all");
    this.button(actions, text("重试失败", "Retry failed"), "rotate-ccw", "retry-failed");
    this.button(actions, text("重建索引", "Rebuild index"), "database", "rebuild-index");
    this.button(actions, text("重建关系图谱", "Rebuild relationship graph"), "network", "rebuild-relationships");
    this.button(actions, text("重建 Bases", "Rebuild Bases"), "table-properties", "rebuild-bases");
    this.button(actions, text("验证配置", "Validate config"), "file-check-2", "config-validate");
    this.button(actions, text("查看配置", "Show config"), "settings-2", "config-show");
    this.button(actions, "Form Flow status", "file-check", "form-flow-status");
    this.button(actions, text("检查更新", "Check updates"), "circle-arrow-up", "update-check");
  }

  renderWorkspaceArtifactsCard(grid) {
    const body = this.section(
      grid,
      "04",
      text("阅读工作区", "READING WORKSPACE"),
      text("独立 Hub、AI 分析、用户笔记与模板集", "Independent Hub, AI analysis, user notes, and template sets"),
      "paperflow-card-accent"
    );
    const actions = this.buttonRow(body);
    this.button(actions, text("模板集列表", "List template sets"), "layout-template", "templates-list");
    this.button(actions, text("验证模板集", "Validate templates"), "badge-check", "templates-validate");
    this.button(actions, text("使用中文模板", "Use Chinese templates"), "languages", "templates-use", () => ({ setId: "academic-zh" }));
    this.button(actions, text("用户笔记迁移预览", "User-note migration preview"), "file-search", "user-notes-plan");
    this.button(actions, text("应用用户笔记迁移", "Apply user-note migration"), "file-output", "user-notes-apply", () => ({}), "danger");
    const hint = body.createEl("p", { cls: "paperflow-card-hint" });
    hint.setText(text("迁移前请确认同步插件处于稳定状态；应用操作会保留备份。", "Ensure sync is settled before applying; a backup is kept."));
  }

  renderActivityCard(grid) {
    const body = this.section(
      grid,
      "06",
      text("运行记录", "Activity"),
      text("仅保留最近 16 KB 输出；不保存凭证", "Only the latest 16 KB is retained; credentials are never stored"),
      "paperflow-card-output"
    );
    const meta = body.createDiv({ cls: "paperflow-runtime-meta" });
    this.runtimeEls.action = meta.createEl("strong");
    this.runtimeEls.time = meta.createEl("span");
    this.runtimeEls.exit = meta.createEl("span");
    this.runtimeEls.output = body.createEl("pre", {
      cls: "paperflow-output"
    });
    this.runtimeEls.cancel = body.createEl("button", {
      text: text("取消当前任务", "Cancel current job"),
      cls: "paperflow-action"
    });
    this.runtimeEls.cancel.addEventListener(
      "click",
      () => void this.plugin.cancelActiveJob("user")
    );
  }

  updateRuntime() {
    if (!this.runtimeEls.output) return;
    const runtime = this.plugin.settings.runtime;
    const running = this.plugin.runningJob;
    this.runtimeEls.action.setText(
      running
        ? text(`运行中：${running}`, `Running: ${running}`)
        : runtime.lastControlAction || text("尚无控制中心操作", "No Control Center action yet")
    );
    this.runtimeEls.time.setText(runtime.lastControlAt || "—");
    const code = runtime.lastControlExitCode;
    this.runtimeEls.exit.setText(
      code === null || code === undefined ? "—" : `exit ${code}`
    );
    this.runtimeEls.exit.toggleClass("is-error", Number(code) !== 0 && code !== null);
    this.runtimeEls.output.setText(
      runtime.lastControlOutput ||
      text("操作输出将在这里显示。", "Command output will appear here.")
    );
    if (this.runtimeEls.cancel) {
      this.runtimeEls.cancel.hidden = !this.plugin.activeChild;
    }
  }
}

class PaperFlowAutomationSettingTab extends PluginSettingTab {
  constructor(app, plugin) {
    super(app, plugin);
    this.plugin = plugin;
  }

  display() {
    const { containerEl } = this;
    containerEl.empty();
    containerEl.createEl("h2", { text: text("PaperFlow 自动化", "PaperFlow Automation") });
    new Setting(containerEl)
      .setName(text("首次设置 / 初始化资料库", "First-run setup / Initialize vault"))
      .setDesc(text("检查 Core、预览初始化内容，并完成 Zotero 与 AI 配置。", "Check Core, preview vault initialization, and finish Zotero and AI setup."))
      .addButton(button => button.setButtonText(text("打开向导", "Open setup")).onClick(() => this.plugin.openSetupWizard()));
    containerEl.createEl("p", {
      text: text(
        "配置为 Core 接管时，自动任务可在 Obsidian 关闭后继续；其余情况由插件在资料库打开时调度。",
        "With Core ownership enabled, automatic tasks can continue while Obsidian is closed; otherwise the plugin schedules tasks while the vault is open."
      )
    });

    new Setting(containerEl)
      .setName(text("PaperFlow 控制中心", "PaperFlow Control Center"))
      .setDesc(
        text(
          "在 Obsidian 内配置 AI、导入论文、同步 GitHub Feed 并执行受控发布。",
          "Configure AI, import papers, sync GitHub Feeds, and run controlled publishing inside Obsidian."
        )
      )
      .addButton((button) => button
        .setButtonText(text("打开控制中心", "Open Control Center"))
        .setCta()
        .onClick(() => void this.plugin.activateControlCenter()));

    new Setting(containerEl)
      .setName(text("启动时打开控制中心", "Open Control Center on startup"))
      .setDesc(
        text(
          "Obsidian 完成工作区加载后自动显示 PaperFlow 界面。",
          "Automatically show PaperFlow after the Obsidian workspace is ready."
        )
      )
      .addToggle((toggle) => toggle
        .setValue(this.plugin.settings.openControlCenterOnStartup)
        .onChange(async (value) => {
          this.plugin.settings.openControlCenterOnStartup = value;
          await this.plugin.saveSettings();
        }));

    new Setting(containerEl)
      .setName(text("启用自动化", "Enable automation"))
      .addToggle((toggle) => toggle
        .setValue(this.plugin.settings.enabled)
        .onChange(async (value) => {
          this.plugin.settings.enabled = value;
          await this.plugin.saveSettings();
          new Notice(text("请重新加载插件使调度变更生效。", "Reload the plugin to apply scheduling changes."));
        }));

    new Setting(containerEl)
      .setName(text("启用 PDF 标注入口", "Enable PDF annotation entry"))
      .setDesc(text(
        "提供命令面板、Ribbon、文件菜单和控制中心入口；所有写入仍由 PaperFlow CLI 完成。",
        "Adds command-palette, ribbon, file-menu, and Control Center entries; all writes still go through the PaperFlow CLI."
      ))
      .addToggle((toggle) => toggle
        .setValue(this.plugin.settings.pdfAnnotationEnabled)
        .onChange(async (value) => {
          this.plugin.settings.pdfAnnotationEnabled = value;
          await this.plugin.saveSettings();
        }));

    new Setting(containerEl)
      .setName(text("优先从 PDF++ 复制当前选区", "Prefer copying the current selection from PDF++"))
      .setDesc(text(
        "仅在命令和剪贴板均可用时调用；失败会打开手动表单，不启用 PDF 直接编辑。",
        "Used only when both the command and clipboard are available; failures open the manual form and never enable direct PDF editing."
      ))
      .addToggle((toggle) => toggle
        .setValue(this.plugin.settings.preferPdfPlusSelectionLinks)
        .onChange(async (value) => {
          this.plugin.settings.preferPdfPlusSelectionLinks = value;
          await this.plugin.saveSettings();
        }));

    new Setting(containerEl)
      .setName(text("Inbox 轮询间隔（分钟）", "Inbox interval (minutes)"))
      .addText((input) => input
        .setValue(String(this.plugin.settings.inboxIntervalMinutes))
        .onChange(async (value) => {
          const parsed = Number(value);
          if (Number.isFinite(parsed) && parsed >= 1) {
            this.plugin.settings.inboxIntervalMinutes = Math.trunc(parsed);
            await this.plugin.saveSettings();
          }
        }));

    new Setting(containerEl)
      .setName(text("每日运行时间", "Daily local time"))
      .setDesc(`${this.plugin.settings.timezone}, HH:mm（时区来自 Workspace）`)
      .addText((input) => input
        .setValue(this.plugin.settings.dailyLocalTime)
        .onChange(async (value) => {
          try {
            parseLocalTime(value);
            this.plugin.settings.dailyLocalTime = value;
            await this.plugin.saveSettings();
          } catch {
            // Keep the last valid value.
          }
        }));

    new Setting(containerEl)
      .setName(text("启动后补跑错过的每日流程", "Catch up missed daily run after startup"))
      .addToggle((toggle) => toggle
        .setValue(this.plugin.settings.catchUpDailyAfterStartup)
        .onChange(async (value) => {
          this.plugin.settings.catchUpDailyAfterStartup = value;
          await this.plugin.saveSettings();
        }));

    containerEl.createEl("pre", { text: this.plugin.statusSummary() });
  }
}

module.exports = PaperFlowAutomationPlugin;
module.exports.__test = {
  resolveWorkspacePython,
  probeSetupRuntime,
  PaperFlowSetupModal,
  PAPER_PROPERTY_LABELS_ZH,
  controlCommands,
  activePaperContext,
  annotationPayload,
  copyPdfPlusSelectionLink,
  githubUrl,
  isInboxRequestPath,
  mergedSettings,
  intervalDue,
  isChinese,
  propertyLabelCss,
  openReadingWorkspace,
  nativePdfPageLink,
  parsePdfAnnotationLink,
  PDF_PLUS_SELECTION_COMMAND,
  safePaperId,
  text,
  workspaceClock,
  workspaceTimezoneFromYaml,
  terminateProcessTree,
  windowsProcessTreeCommand,
  redactAutomationLog,
  automationLogText,
  createAutomationLogRedactor,
  redactCommandArguments,
  AUTOMATION_LOG_MAX_BYTES
};
