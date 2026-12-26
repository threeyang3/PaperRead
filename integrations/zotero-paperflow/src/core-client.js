/* global fetch */

"use strict";

function normalizeLoopbackUrl(value) {
  const parsed = new URL(String(value || ""));
  if (!["http:", "https:"].includes(parsed.protocol)) {
    throw new Error("PaperFlow Core URL must use http or https");
  }
  if (!["127.0.0.1", "localhost", "[::1]", "::1"].includes(parsed.hostname)) {
    throw new Error("PaperFlow Core must use a loopback URL");
  }
  if (parsed.username || parsed.password || parsed.search || parsed.hash) {
    throw new Error("PaperFlow Core URL must not contain credentials or query data");
  }
  return `${parsed.protocol}//${parsed.host}${parsed.pathname.replace(/\/$/, "")}`;
}

class PaperFlowCoreClient {
  static summarizeJobs(records, now = new Date()) {
    const formatter = new Intl.DateTimeFormat("sv-SE", {
      timeZone: "Asia/Shanghai", year: "numeric", month: "2-digit", day: "2-digit",
      hour: "2-digit", minute: "2-digit", hourCycle: "h23",
    });
    const timestamp = (value) => {
      const text = String(value || "").trim();
      if (!text) return null;
      // Legacy unzoned scheduler timestamps are Beijing local time.
      const normalized = /(?:Z|[+-]\d\d:\d\d)$/i.test(text)
        ? text : `${text.replace(" ", "T")}+08:00`;
      const date = new Date(normalized);
      return Number.isFinite(date.getTime()) ? date : null;
    };
    const today = formatter.format(now).slice(0, 10);
    const jobs = (Array.isArray(records) ? records : []).map(job => ({
      job, date: timestamp(job.updated_at || job.created_at),
    })).sort((a, b) => (b.date?.getTime() ?? 0) - (a.date?.getTime() ?? 0));
    const active = new Set(["queued", "running", "cancellation-requested"]);
    const counts = { active: 0, todayFailed: 0, historicalFailed: 0, undatedFailed: 0 };
    for (const { job, date } of jobs) {
      if (active.has(job.status)) counts.active++;
      if (["failed", "interrupted"].includes(job.status)) {
        if (!date) counts.undatedFailed++;
        else if (formatter.format(date).slice(0, 10) < today) counts.historicalFailed++;
        else counts.todayFailed++;
      }
    }
    const kinds = { analysis: "分析", render: "渲染", "subscription-sync": "订阅同步" };
    const statuses = { completed: "已完成", failed: "失败", interrupted: "中断",
      queued: "排队中", running: "运行中", cancelled: "已取消", skipped: "已跳过",
      "cancellation-requested": "正在取消", "completed-after-cancel-request": "取消请求前已完成" };
    const lines = jobs.slice(0, 3).map(({ job, date }) =>
      `${date ? formatter.format(date) : "时间未知"} · ${kinds[job.kind] || job.kind || "任务"} · ${statuses[job.status] || job.status || "未知"}` +
      (job.paper_uid ? ` · ${job.paper_uid}` : ""));
    const message = jobs.length
      ? `最近 ${jobs.length} 个作业：进行中 ${counts.active}，今日失败 ${counts.todayFailed}，历史失败 ${counts.historicalFailed}` +
        (counts.undatedFailed ? `，时间未知的失败 ${counts.undatedFailed}` : "") +
        `\n${lines.join("\n")}\n历史失败保留作诊断，不代表连接失败。时间：北京时间。`
      : "暂无任务";
    return { ...counts, message };
  }

  constructor(baseUrl = "http://127.0.0.1:23140", token = "", options = {}) {
    this.baseUrl = normalizeLoopbackUrl(baseUrl);
    this.token = "";
    this.pairingId = "";
    this.pairingSecret = "";
    this.localSession = options.localSession || null;
    this.onSession = typeof options.onSession === "function" ? options.onSession : null;
    this.setToken(token);
    this.setPairing(options.pairingId || "", options.pairingSecret || "");
  }

  setSession(baseUrl, token) {
    this.baseUrl = normalizeLoopbackUrl(baseUrl);
    this.setToken(token);
    return this;
  }

  setToken(token) {
    const value = String(token || "").trim();
    if (value && (value.length < 16 || value.length > 256 || /\s/.test(value))) {
      throw new Error("PaperFlow Core session token is invalid");
    }
    this.token = value;
    return this;
  }

  setPairing(pairingId, pairingSecret) {
    const id = String(pairingId || "").trim();
    const secret = String(pairingSecret || "").trim();
    if ((id && !secret) || (!id && secret)) {
      throw new Error("Core pairing credentials are incomplete");
    }
    if (id && (id.length > 128 || secret.length < 16 || secret.length > 256 || /\s/.test(secret))) {
      throw new Error("Core pairing credentials are invalid");
    }
    this.pairingId = id;
    this.pairingSecret = secret;
    return this;
  }

  async _fetch(method, path, { headers = {}, body, auth = true, retry = true } = {}) {
    // Bind this request to a snapshot of the selected Vault's live session.
    let local;
    try {
      local = this.localSession ? await this.localSession() : null;
    } catch (error) {
      error.coreUnreachable = true;
      throw error;
    }
    const base = local ? normalizeLoopbackUrl(local.baseUrl) : this.baseUrl;
    if (local && auth) {
      let proof;
      try {
        const healthOptions = { cache: "no-store", redirect: "error" };
        if (typeof AbortSignal !== "undefined" && typeof AbortSignal.timeout === "function") {
          healthOptions.signal = AbortSignal.timeout(5000);
        }
        proof = await fetch(base + "/health", healthOptions);
      } catch (error) {
        error.coreUnreachable = true;
        throw error;
      }
      let identity = null;
      if (proof.ok) {
        try {
          identity = await proof.json();
        } catch {
          identity = null;
        }
      }
      if (!identity || identity.service !== "paperflow-core" || identity.status !== "ready" ||
          !local.instanceId || identity.instance_id !== local.instanceId) {
        throw new Error("所选论文库的 Core 会话已改变，请稍后重试。");
      }
    }
    if (auth && !local && !this.token) {
      if (this.pairingId && this.pairingSecret) await this.refreshSession();
      else {
        const error = new Error("Core session token is not configured");
        error.needsPairing = true;
        throw error;
      }
    }
    const requestHeaders = { ...headers };
    if (auth) requestHeaders.Authorization = `Bearer ${local ? local.token : this.token}`;
    let response;
    try {
      const fetchOptions = {
        redirect: "error",
        method,
        headers: requestHeaders,
        body,
        cache: "no-store",
      };
      if (typeof AbortSignal !== "undefined" && typeof AbortSignal.timeout === "function") {
        fetchOptions.signal = AbortSignal.timeout(30000);
      }
      response = await fetch(`${base}${path}`, fetchOptions);
    } catch (_error) {
      const error = new Error("PaperFlow Core 不可达，请确认本机服务已启动。");
      error.coreUnreachable = true;
      throw error;
    }
    if (!local && auth && retry && response.status === 401 && this.pairingId && this.pairingSecret) {
      await this.refreshSession();
      return this._fetch(method, path, { headers, body, auth, retry: false });
    }
    return response;
  }

  async _request(method, path, body, { auth = true, plainText = false } = {}) {
    const headers = { Accept: "application/json" };
    let encoded;
    if (body !== undefined) {
      headers["Content-Type"] = plainText ? "text/plain; charset=utf-8" : "application/json; charset=utf-8";
      encoded = plainText ? body : JSON.stringify(body);
    }
    const response = await this._fetch(method, path, {
      headers,
      body: encoded,
      auth,
    });
    let value = null;
    try { value = await response.json(); } catch (_error) {}
    if (!response.ok) {
      const detail = value && value.error ? `: ${value.error}` : "";
      const error = new Error(`Core HTTP ${response.status}${detail}`);
      error.httpStatus = response.status;
      error.receipt = value;
      error.needsPairing = response.status === 401;
      throw error;
    }
    if (!value || typeof value !== "object" || Array.isArray(value)) {
      throw new Error("PaperFlow Core 返回了无效响应，无法确认操作结果。");
    }
    return value;
  }

  health() { return this._request("GET", "/health", undefined, { auth: false }); }

  async createPairing(clientName = "PaperFlow for Zotero") {
    const value = await this._request("POST", "/zotero/pairings", {
      client_name: String(clientName || "PaperFlow for Zotero"),
    });
    this.setPairing(value?.pairing_id || "", value?.pairing_secret || "");
    return value;
  }

  async refreshSession() {
    if (!this.pairingId || !this.pairingSecret) {
      throw new Error("Core pairing is not configured");
    }
    const response = await this._fetch("POST", "/zotero/session/refresh", {
      headers: {
        Accept: "application/json",
        "Content-Type": "application/json; charset=utf-8",
      },
      body: JSON.stringify({
        pairing_id: this.pairingId,
        pairing_secret: this.pairingSecret,
      }),
      auth: false,
      retry: false,
    });
    let value = null;
    try { value = await response.json(); } catch (_error) {}
    if (!response.ok || !value?.session_token) {
      const error = new Error("Core pairing refresh failed; reconnect once to repair pairing");
      error.needsPairing = response.status === 401;
      throw error;
    }
    this.setToken(value.session_token);
    if (this.onSession) this.onSession(this.token);
    return value;
  }

  readpaperSync(auditUid = "") {
    const query = auditUid ? "?audit=" + encodeURIComponent(auditUid) : "";
    return this._request("GET", "/zotero/readpaper-sync" + query);
  }

  getPaper(paperUid) {
    return this._request("GET", `/papers/${encodeURIComponent(String(paperUid || ""))}`);
  }

  async paperPdf(paperUid) {
    const response = await this._fetch(
      "GET",
      `/zotero/pdf/${encodeURIComponent(String(paperUid || ""))}`,
      { headers: { Accept: "application/pdf" } }
    );
    if (!response.ok) {
      let detail = "";
      try {
        const value = await response.json();
        detail = value?.error ? `: ${value.error}` : "";
      } catch (_error) {}
      throw new Error(`Core HTTP ${response.status}${detail}`);
    }
    const bytes = new Uint8Array(await response.arrayBuffer());
    if (bytes.length <= 5 || bytes.length > 100 * 1024 * 1024 ||
        bytes[0] !== 0x25 || bytes[1] !== 0x50 || bytes[2] !== 0x44 ||
        bytes[3] !== 0x46 || bytes[4] !== 0x2d) {
      throw new Error("Core returned an invalid PDF");
    }
    return {
      bytes,
      sha256: String(response.headers?.get?.("X-PaperFlow-Sha256") || "").toLowerCase(),
      filename: String(response.headers?.get?.("X-PaperFlow-Filename") || "paperflow-paper.pdf"),
    };
  }

  prepareGptPro(uid, provider, sha256) {
    return this._request("POST", `/zotero/web-prepare/${encodeURIComponent(uid)}`, { provider, pdf_sha256: sha256 });
  }

  confirmVersion(identity) {
    if (identity?.confirmed !== true) throw Error("请先确认切换论文版本。");
    return this._request("POST", "/zotero/versions/confirm", identity);
  }

  async importCopiedReply(paperUid, content, acceptedProvider) {
    const query = acceptedProvider ? `?accept_provider=${encodeURIComponent(acceptedProvider)}` : "";
    const route = `/zotero/web-result/${encodeURIComponent(paperUid)}${query}`;
    const delays = [300, 900, 1800];
    for (let attempt = 0; ; attempt++) {
      try {
        return await this._request("POST", route, content, { plainText: true });
      } catch (error) {
        if (error.receipt?.status !== "workspace-busy" || attempt >= delays.length) throw error;
        await new Promise(resolve => setTimeout(resolve, delays[attempt]));
      }
    }
  }

  aiMarkdown(paperUid, itemKey = "") {
    const query = itemKey ? `?item_key=${encodeURIComponent(String(itemKey))}` : "";
    return this._request("GET", `/zotero/markdown/${encodeURIComponent(String(paperUid || ""))}${query}`);
  }

  itemStatus(itemKey) {
    return this._request("GET", `/zotero/items/${encodeURIComponent(String(itemKey || ""))}/status`);
  }

  itemWorkspace(itemKey) {
    return this._request("GET", `/zotero/items/${encodeURIComponent(String(itemKey || ""))}/workspace`);
  }

  readingBoard(libraryID, after = "", selected = "") {
    if (!Number.isSafeInteger(libraryID) || libraryID <= 0 ||
        [after, selected].some(key => typeof key !== "string" || (key && !/^[A-Z0-9]{8}$/.test(key)))) {
      throw Error("阅读工作台缺少有效的文库或条目标识。");
    }
    const cursor = after ? "&after=" + after : "";
    const focus = selected ? "&selected=" + selected : "";
    return this._request("GET", "/zotero/reading-board?library_id=" + libraryID + cursor + focus);
  }

  annotations(paperUid) {
    return this._request("GET", `/zotero/annotations/${encodeURIComponent(String(paperUid || ""))}`);
  }

  importPaper(paper, checkPdf = false) {
    return this._request("POST", "/zotero/papers/import", { paper, check_pdf: checkPdf });
  }

  async uploadPdfChunk(paperUid, bytes, { offset = 0, total, sha256, filename = "paper.pdf", itemKey = "" } = {}) {
    if (!(bytes instanceof ArrayBuffer) && !(ArrayBuffer.isView(bytes))) {
      throw new Error("PDF chunk must be an ArrayBuffer or typed array");
    }
    const value = bytes instanceof ArrayBuffer ? bytes : bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength);
    const headers = {
      Accept: "application/json",
      "Content-Type": "application/pdf",
      "X-PaperFlow-Offset": String(offset),
      "X-PaperFlow-Total": String(total),
      "X-PaperFlow-Sha256": String(sha256 || ""),
      "X-PaperFlow-Filename": String(filename || "paper.pdf"),
      "X-PaperFlow-Item-Key": String(itemKey || ""),
    };
    const response = await this._fetch(
      "POST",
      `/zotero/staging/${encodeURIComponent(String(paperUid || ""))}`,
      { headers, body: value }
    );
    let result = null;
    try { result = await response.json(); } catch (_error) {}
    if (!response.ok) {
      const detail = result && result.error ? `: ${result.error}` : "";
      throw new Error(`Core HTTP ${response.status}${detail}`);
    }
    return result;
  }

  mirrorAnnotation(payload) { return this._request("POST", "/zotero/annotations", payload); }

  migrationResults(payload) { return this._request("POST", "/zotero/migration/results", payload); }

  sendEvent(payload) { return this._request("POST", "/zotero/events", payload); }

  enqueueAnalysis(payload) { return this._request("POST", "/analysis/jobs", payload); }

  enqueueRender(payload) { return this._request("POST", "/render/jobs", payload); }

  syncSubscriptions(payload = {}) { return this._request("POST", "/subscriptions/sync", payload); }
  subscriptionInbox({ limit = 100, status = "" } = {}) {
    const value = Math.max(1, Math.min(500, Number(limit) || 100));
    const query = `limit=${encodeURIComponent(String(value))}${status ? `&status=${encodeURIComponent(String(status))}` : ""}`;
    return this._request("GET", `/subscriptions/inbox?${query}`);
  }
  subscriptionInboxItem(paperUid) {
    return this._request("GET", `/subscriptions/inbox/${encodeURIComponent(String(paperUid || ""))}`);
  }
  subscriptionStatus() { return this._request("GET", "/subscriptions/status"); }
  subscriptionDecision(payload) { return this._request("POST", "/subscriptions/inbox/decision", payload); }

  communityPlan(payload) { return this._request("POST", "/community/publish-plan", payload); }
  publishCommunity(payload) { return this._request("POST", "/community/publish", payload); }
  communityPaper(paperUid) {
    return this._request("GET", `/community/papers/${encodeURIComponent(String(paperUid || ""))}`);
  }

  jobs(limit = 20) {
    const value = Math.max(1, Math.min(200, Number(limit) || 20));
    return this._request("GET", `/jobs?limit=${value}`);
  }

  job(jobId) {
    return this._request("GET", `/jobs/${encodeURIComponent(String(jobId || ""))}`);
  }

  cancelJob(jobId) {
    return this._request(
      "POST",
      `/jobs/${encodeURIComponent(String(jobId || ""))}/cancel`,
      {}
    );
  }

  retryJob(jobId) {
    return this._request("POST", `/jobs/${encodeURIComponent(String(jobId || ""))}/retry`, {});
  }
}

// Zotero 9 loads plugin sub-scripts in a strict bootstrap sandbox. Export
// explicitly through globalThis; top-level `this` is not a reliable target in
// that environment.
globalThis.PaperFlowCoreClient = PaperFlowCoreClient;
globalThis.PaperFlowNormalizeCoreUrl = normalizeLoopbackUrl;
